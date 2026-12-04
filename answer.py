"""Grounded answer service: retrieve evidence, answer with per-sentence citations,
refuse when the evidence does not support an answer.

Run: python answer.py "How can my company sponsor a capstone project?"
     python answer.py --json "..."
Requires an existing vector_db (python vector_search.py index chunks.json) and
an LLM endpoint (see llm.py; NVIDIA_API_KEY for development).

Design, so the numbers in eval/ mean something:
- Every sentence of the answer must end with a citation [n] that maps to one
  of the retrieved passages. Sentences without a valid citation are dropped
  before the answer is returned, so an uncited claim never reaches the user.
- If the model cannot support an answer it replies NO_VERIFIED_ANSWER. The
  service then still returns the closest official page as a handoff, so a
  refusal is never a dead end.
- The retrieval gate is deliberately loose (evidence is always shown to the
  model); the model's refusal plus the citation filter do the real work.

Honest limitation: citation presence is checked, citation correctness is not;
that is what eval/claims.py measures.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import functools

import hybrid_search
from hybrid_search import retrieve
from llm import chat

# hybrid_search.retrieve reloads the MiniLM model on every call (~3 s and a lot of RAM
# under concurrent requests). Cache it here so this service pays once per process.
# ponytail: proper fix is the same one-line cache inside vector_search.embedding_tools, as its own PR.
hybrid_search.embedding_tools = functools.lru_cache(maxsize=1)(hybrid_search.embedding_tools)
# Ten concurrent first requests each loaded the model and crashed (measured 2026-10-14), so
# retrieval is serialized; it takes ~0.3 s once cached and the model call runs outside the lock.
import os
import threading
_retrieval_lock = threading.Lock()
# The free NVIDIA endpoint returns 429 at ~10 simultaneous long prompts (measured 2026-10-14):
# cap in-flight model calls so extra users queue instead of getting an error.
_llm_slots = threading.Semaphore(int(os.environ.get("NAVIGATOR_LLM_CONCURRENCY", "4")))
# Refuse before calling the model when even the best passage is far from the question. Measured
# 2026-10-29 over eval/queries.jsonl: every in-scope question's best passage scores >= 0.51 cosine,
# "football tickets" 0.25, "dean's home address" 0.45; two of the five out-of-scope questions score
# above 0.5 and are still left to the model's own refusal. The 12B local model answered the football
# question with citations before this gate existed.
# ponytail: one global threshold; per-category or a reranker if in-scope refusals show up in claims.csv.
MIN_SIMILARITY = float(os.environ.get("NAVIGATOR_MIN_SIMILARITY", "0.45"))


DB = Path(__file__).with_name("vector_db")  # next to this file, not the current directory


def warm_up(db=DB):
    """Load the embedding model once before serving traffic."""
    with _retrieval_lock:
        retrieve("warm up", db, 1)

REFUSAL = "NO_VERIFIED_ANSWER"
TOP_K = 5
SYSTEM = f"""You help external organizations (companies, recruiters, research partners, donors) find official Penn State College of Engineering resources.

Rules:
1. Use ONLY the numbered evidence passages below. Do not use outside knowledge.
2. Every sentence must end with a citation like [2] naming the passage that supports it. A sentence may cite more than one passage: [1][3].
3. Name specific pages, programs, offices, and contacts from the evidence when they exist.
   Write for the organization asking: what the employer or partner does, not what students do.
4. If the evidence does not directly answer the question asked, reply with exactly {REFUSAL} and nothing else. Never answer a different question than the one asked, and never write a sentence saying the evidence lacks something.
5. Answer in at most 5 sentences. No preamble.
6. Your first line must be exactly ANSWERABLE or {REFUSAL}, on its own line, before anything else. If the question is outside the evidence, there is nothing else."""


def build_prompt(question, evidence):
    blocks = [f"[{i}] {e['title']}\nURL: {e['sources'][0]['url']}\n{e['text']}"
              for i, e in enumerate(evidence, 1)]
    return f"Evidence:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


# Sentence boundary: end punctuation or a citation bracket, then whitespace, except after the
# abbreviations this corpus actually uses ("Dr. Parkinson", "Ph.D. students"). eval/claims.py keeps a copy.
SENT_SPLIT = re.compile(r"(?<!\bDr\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)(?<!\bProf\.)(?<!\bSt\.)(?<!\bvs\.)(?<!\bNo\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bPh\.D\.)(?<!\bU\.S\.)(?<=[.!?\]])\s+")


def keep_cited(text, n):
    """Keep only sentences that carry at least one citation in 1..n."""
    kept = []
    for sent in SENT_SPLIT.split(text.strip()):
        cites = [int(c) for c in re.findall(r"\[(\d+)\]", sent)]
        if cites and all(1 <= c <= n for c in cites):
            kept.append(sent.strip())
    return " ".join(kept)


# Pages written for students or faculty (URL path /students/, /facultystaff/) can outrank the employer
# page: "how do I attend a career fair" returned the student events page first and the employer one
# fourth (stakeholder feedback, 2026-12-03). The audience here is external partners, so those pages go
# after every other candidate; they still surface when nothing else matches.
# ponytail: one URL rule; a per-page audience label from enrich.py if more than two paths ever need it.
STUDENT_PATHS = ("/students/", "/facultystaff/")


def partner_first(evidence):
    """Stable: student/faculty pages move behind the rest, order otherwise unchanged."""
    return sorted(evidence, key=lambda e: any(p in e["sources"][0]["url"] for p in STUDENT_PATHS))


def one_per_page(evidence):
    """Merge passages that share a URL into one block, so a page is numbered and listed once.
    A tester saw ten source links with two destinations (2026-12-03)."""
    merged = {}
    for e in evidence:
        url = e["sources"][0]["url"]
        if url in merged:
            merged[url]["text"] += "\n...\n" + e["text"]
        else:
            merged[url] = dict(e)
    return list(merged.values())


def retrieve_for_partners(question, db=DB, top_k=TOP_K, retriever=retrieve):
    """retrieve() for an external-partner audience: twice the candidates, one block per page,
    student pages last, then the top_k. eval/run_eval.py scores this function."""
    return partner_first(one_per_page(retriever(question, db, 2 * top_k)))[:top_k]


def answer(question, db=DB, top_k=TOP_K, llm=chat, retriever=retrieve):
    t0 = time.perf_counter()
    with _retrieval_lock:
        evidence = retrieve_for_partners(question, db, top_k, retriever)
    t1 = time.perf_counter()
    if not evidence or max(e.get("cosine_similarity", 1.0) for e in evidence) < MIN_SIMILARITY:
        reply = REFUSAL  # nothing close enough to be worth a model call
    else:
        with _llm_slots:
            reply = llm([{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": build_prompt(question, evidence)}])
    timing = {"retrieval_s": round(t1 - t0, 2), "model_s": round(time.perf_counter() - t1, 2)}
    reply = re.sub(r"^\s*ANSWERABLE\s*", "", reply)  # decision line, see SYSTEM rule 6
    cited_text = "" if REFUSAL in reply[:40] else keep_cited(reply, len(evidence))
    used = sorted({int(c) for c in re.findall(r"\[(\d+)\]", cited_text)})
    citations = [{"n": i, "title": evidence[i - 1]["title"], "url": evidence[i - 1]["sources"][0]["url"]}
                 for i in used]
    refused = not cited_text
    out = {"question": question, "answer": cited_text, "refused": refused, "citations": citations,
           "evidence": [{"n": i, "title": e["title"], "url": e["sources"][0]["url"], "text": e["text"]}
                        for i, e in enumerate(evidence, 1)],
           "timing": timing}  # where the seconds go: retrieval is ~0.3 s, the rest is the model host
    if refused:
        # Hand off to the top page only when keyword and vector search agree it is
        # close (both rank <= 3). A keyword-only hit sends "football tickets" to the
        # internships page (measured 2026-10-14); then the contact page is the safer handoff.
        top = evidence[0] if evidence and all(
            (evidence[0].get(k) or 99) <= 3 for k in ("keyword_rank", "vector_rank")) else None
        out["fallback"] = ({"title": top["title"], "url": top["sources"][0]["url"]} if top
                           else {"title": "Connect with Career Resources & Employer Relations",
                                 "url": "https://career.engr.psu.edu/connect.aspx"})
    return out


def render(out):
    """Plain text for the chat widget (it renders textContent, never HTML)."""
    if out["refused"]:
        msg = "I couldn't verify an answer to that from official Penn State Engineering pages."
        if out.get("fallback"):
            msg += f"\nThe closest official page is: {out['fallback']['title']}\n{out['fallback']['url']}"
        return msg
    lines = [out["answer"], "", "Sources:"]
    lines += [f"[{c['n']}] {c['title']}\n{c['url']}" for c in out["citations"]]
    return "\n".join(lines)


def _selfcheck():
    assert keep_cited("Post jobs on Nittany Lion Careers [1]. I think so. Fees apply [2][1].", 2) == \
        "Post jobs on Nittany Lion Careers [1]. Fees apply [2][1]."
    assert keep_cited("Made up fact [7].", 2) == ""
    fake_ev = [{"title": "T", "sources": [{"url": "https://x.psu.edu/a"}], "text": "t", "keyword_rank": 1, "vector_rank": 2}]
    fake_ret = lambda q, db, k: fake_ev
    out = answer("q", llm=lambda m: "ANSWERABLE\nYes [1].", retriever=fake_ret)
    assert out["answer"] == "Yes [1]." and out["citations"][0]["url"] == "https://x.psu.edu/a" and not out["refused"]
    out = answer("q", llm=lambda m: REFUSAL, retriever=fake_ret)
    assert out["refused"] and out["fallback"]["url"] == "https://x.psu.edu/a"
    weak = [{**fake_ev[0], "vector_rank": 20}]  # keyword-only hit: hand off to the contact page instead
    out = answer("q", llm=lambda m: REFUSAL, retriever=lambda q, db, k: weak)
    assert out["fallback"]["url"].endswith("/connect.aspx")
    print("selfcheck ok")


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("question", nargs="?")
    p.add_argument("--db", type=Path, default=DB)
    p.add_argument("--json", action="store_true")
    p.add_argument("--selfcheck", action="store_true")
    a = p.parse_args()
    if a.selfcheck:
        return _selfcheck()
    if not a.question:
        p.error("question required")
    out = answer(a.question, a.db)
    print(json.dumps(out, ensure_ascii=False, indent=2) if a.json else render(out))


if __name__ == "__main__":
    main()
