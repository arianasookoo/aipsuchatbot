import answer
from answer import build_prompt, keep_cited, render


def page(title, url, keyword_rank=1, vector_rank=1):
    return {"title": title, "sources": [{"url": url}], "text": f"About {title}.",
            "keyword_rank": keyword_rank, "vector_rank": vector_rank}


EVIDENCE = [page("Sponsor a Project", "https://x.psu.edu/sponsor"),
            page("Post a Job", "https://x.psu.edu/jobs")]


def ask(reply, evidence=EVIDENCE):
    return answer.answer("q", llm=lambda messages: reply, retriever=lambda q, db, k: evidence)


def test_keep_cited_keeps_valid_citations():
    assert keep_cited("Sponsor here [1]. Post jobs there [2][1].", 2) == "Sponsor here [1]. Post jobs there [2][1]."


def test_keep_cited_drops_uncited_sentence():
    assert keep_cited("Sponsor here [1]. I think so.", 2) == "Sponsor here [1]."


def test_keep_cited_drops_out_of_range_citation():
    assert keep_cited("Sponsor here [1]. Made up [3]. Mixed [1][3].", 2) == "Sponsor here [1]."


def test_keep_cited_splits_after_bracket_without_period():
    assert keep_cited("Sponsor here [1] I think so.", 2) == "Sponsor here [1]"


def test_keep_cited_empty_string():
    assert keep_cited("", 2) == ""


def test_build_prompt_numbers_evidence_from_one():
    prompt = build_prompt("How do I sponsor?", EVIDENCE)
    assert "[1] Sponsor a Project\nURL: https://x.psu.edu/sponsor\nAbout Sponsor a Project." in prompt
    assert "[2] Post a Job\nURL: https://x.psu.edu/jobs\nAbout Post a Job." in prompt
    assert "[0]" not in prompt


def test_build_prompt_ends_with_question():
    assert build_prompt("How do I sponsor?", EVIDENCE).endswith("Question: How do I sponsor?")


def test_answer_answerable_reply():
    out = ask("ANSWERABLE\nPost jobs there [2]. Sponsor here [1].")
    assert out["answer"] == "Post jobs there [2]. Sponsor here [1]."
    assert out["refused"] is False
    # citations come back sorted by number, not in order of first use
    assert [c["n"] for c in out["citations"]] == [1, 2]
    assert out["citations"][0]["url"] == "https://x.psu.edu/sponsor"


def test_answer_refusal_falls_back_to_top_evidence():
    out = ask(answer.REFUSAL, [page("Sponsor a Project", "https://x.psu.edu/sponsor", 3, 3)])
    assert out["refused"] is True
    assert out["answer"] == ""
    assert out["fallback"]["url"] == "https://x.psu.edu/sponsor"


def test_answer_refusal_falls_back_to_contact_page_when_vector_rank_is_weak():
    out = ask(answer.REFUSAL, [page("Sponsor a Project", "https://x.psu.edu/sponsor", 1, 4)])
    assert out["refused"] is True
    assert out["fallback"]["url"].endswith("/connect.aspx")


def test_answer_all_citations_out_of_range_is_refused():
    out = ask("ANSWERABLE\nMade up [7]. Also made up [9].")
    assert out["refused"] is True
    assert out["answer"] == ""


def test_render_refused_shows_fallback_url():
    text = render(ask(answer.REFUSAL))
    assert "https://x.psu.edu/sponsor" in text


def test_render_answered_lists_sources():
    text = render(ask("ANSWERABLE\nSponsor here [1]. Post jobs there [2]."))
    assert text.splitlines()[2] == "Sources:"
    assert "[1] Sponsor a Project\nhttps://x.psu.edu/sponsor" in text
    assert "[2] Post a Job\nhttps://x.psu.edu/jobs" in text


def test_keep_cited_does_not_split_on_abbreviations():
    assert keep_cited("Contact Dr. Jane Smith at the Learning Factory [1].", 2) == "Contact Dr. Jane Smith at the Learning Factory [1]."
    assert keep_cited("Ph.D. students may apply [2]. Unsupported claim here.", 2) == "Ph.D. students may apply [2]."


def test_far_evidence_is_refused_without_a_model_call():
    far = [{**EVIDENCE[0], "cosine_similarity": 0.2, "keyword_rank": 9, "vector_rank": 9}]
    calls = []
    out = answer.answer("football tickets", llm=lambda m: calls.append(m) or "Made up [1].", retriever=lambda q, db, k: far)
    assert out["refused"] and not calls
    assert out["fallback"]["url"] == "https://career.engr.psu.edu/connect.aspx"


# 2026-12-04: stakeholder feedback (duplicate source links, student pages ranked above employer pages)

def test_one_per_page_merges_passages_with_the_same_url():
    ev = [page("Post a Job", "https://x.psu.edu/jobs"), page("Post a Job", "https://x.psu.edu/jobs"),
          page("Sponsor", "https://x.psu.edu/sponsor")]
    out = answer.one_per_page(ev)
    assert [e["sources"][0]["url"] for e in out] == ["https://x.psu.edu/jobs", "https://x.psu.edu/sponsor"]
    assert out[0]["text"].count("About Post a Job.") == 2      # both passages kept, one block
    assert ev[0]["text"] == "About Post a Job."                 # input not mutated


def test_partner_first_moves_student_pages_behind_the_rest():
    ev = [page("Student events", "https://x.psu.edu/students/types-of-events.aspx"),
          page("Employer events", "https://x.psu.edu/employers/types-of-events.aspx"),
          page("Calendar", "https://x.psu.edu/calendar.aspx")]
    assert [e["title"] for e in answer.partner_first(ev)] == ["Employer events", "Calendar", "Student events"]


def test_retrieve_for_partners_asks_for_twice_k_and_returns_k():
    asked = []
    def fake(q, db, k):
        asked.append(k)
        return [page(f"P{i}", f"https://x.psu.edu/p{i}") for i in range(k)]
    out = answer.retrieve_for_partners("q", None, 3, fake)
    assert asked == [6] and [e["title"] for e in out] == ["P0", "P1", "P2"]


def test_answer_reports_retrieval_and_model_seconds():
    out = ask("ANSWERABLE\nPost jobs there [2].")
    assert set(out["timing"]) == {"retrieval_s", "model_s"}
    assert out["timing"]["retrieval_s"] >= 0 and out["timing"]["model_s"] >= 0
