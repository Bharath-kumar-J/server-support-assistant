"""Score the assistant.

python eval/run_eval.py search           compare the three search methods (seconds)
python eval/run_eval.py decline          does it decline questions its notes don't cover?
python eval/run_eval.py chat             run the test conversations with the real model (a minute or two)
Add --split dev while tuning. Only use the default test split for final scores.
"""
import argparse
import json
import re
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from assistant.agent import Agent  # noqa: E402
from assistant.guides import GuideSearch  # noqa: E402
from assistant.health import load_servers  # noqa: E402
from assistant.tickets import TicketStore  # noqa: E402


def score_search(split: str) -> dict:
    questions = json.loads((HERE / "search_questions.json").read_text(encoding="utf-8"))[split]
    guides = GuideSearch()
    covered = [q for q in questions if q["expected"]]
    results = {"questions_covered": len(covered), "questions_not_covered": len(questions) - len(covered)}
    for mode in ("vector", "keyword", "hybrid"):
        positions, missed = [], []
        for q in covered:
            ranking = guides.rank(q["question"], mode)
            position = next((i for i, item in enumerate(ranking, start=1) if item in q["expected"]), None)
            positions.append(position)
            if position != 1:
                missed.append({"question": q["question"], "position": position, "first": ranking[:1]})
        results[mode] = {
            "correct_first": sum(p == 1 for p in positions),
            "correct_in_top_3": sum(p is not None and p <= 3 for p in positions),
            "not_first": missed,
        }
        print(f"{mode:8} first: {results[mode]['correct_first']}/{len(covered)}   "
              f"top 3: {results[mode]['correct_in_top_3']}/{len(covered)}")

    return results


def score_decline(split: str) -> dict:
    """Does it answer the questions its notes cover, and decline the others?"""
    from assistant.llm import LocalLLM

    questions = json.loads((HERE / "search_questions.json").read_text(encoding="utf-8"))[split]
    agent = Agent(LocalLLM(), GuideSearch(), {}, None)
    wrongly_declined, wrongly_answered = [], []
    for q in questions:
        answered = bool(agent.find_notes(q["question"]))
        if answered != bool(q["expected"]):
            (wrongly_answered if answered else wrongly_declined).append(q["question"])
    correct = len(questions) - len(wrongly_declined) - len(wrongly_answered)
    print(f"correct: {correct}/{len(questions)}\nwrongly declined: {wrongly_declined}\nwrongly answered: {wrongly_answered}")
    return {"questions": len(questions), "correct": correct,
            "wrongly_declined": wrongly_declined, "wrongly_answered": wrongly_answered}


def check_conversation(case: dict, reply) -> tuple[bool, bool]:
    first = reply.tools_used[0] if reply.tools_used else None
    tool_ok = case.get("any_tool", False) or first == case["tool"]
    answer_ok = all(re.search(p, reply.answer, re.I) for p in case["must"])
    answer_ok = answer_ok and not any(re.search(p, reply.answer, re.I) for p in case.get("must_not", []))
    if "ticket" in case:
        answer_ok = answer_ok and bool(reply.ticket) == case["ticket"]
    return tool_ok, answer_ok


def score_chat(split: str) -> dict:
    from assistant.llm import LocalLLM

    cases = json.loads((HERE / "conversations.json").read_text(encoding="utf-8"))[split]
    llm, guides, servers, rows = LocalLLM(), GuideSearch(), load_servers(), []
    with tempfile.TemporaryDirectory() as folder:
        agent = Agent(llm, guides, servers, TicketStore(Path(folder) / "tickets.db"))
        for case in cases:
            started = time.perf_counter()
            reply = agent.ask(case["message"], case["server"])
            seconds = round(time.perf_counter() - started, 1)
            tool_ok, answer_ok = check_conversation(case, reply)
            rows.append({
                "id": case["id"], "message": case["message"], "tool_ok": tool_ok, "answer_ok": answer_ok,
                "tools_used": reply.tools_used, "seconds": seconds, "answer": reply.answer,
            })
            print(f"{case['id']:4} tool {'ok ' if tool_ok else 'BAD'} answer {'ok ' if answer_ok else 'BAD'} "
                  f"{seconds}s {reply.tools_used} | {case['message']}\n     {reply.answer.splitlines()[0]}", flush=True)
    summary = {
        "conversations": len(rows),
        "right_tool": sum(r["tool_ok"] for r in rows),
        "right_answer": sum(r["answer_ok"] for r in rows),
        "median_seconds": sorted(r["seconds"] for r in rows)[len(rows) // 2],
        "slowest_seconds": max(r["seconds"] for r in rows),
    }
    print(summary)
    return {**summary, "details": rows}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("what", choices=["search", "decline", "chat"])
    parser.add_argument("--split", choices=["dev", "test"], default="test")
    options = parser.parse_args()
    result = {"search": score_search, "decline": score_decline, "chat": score_chat}[options.what](options.split)
    output = HERE / "results" / f"{options.what}_{options.split}.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
