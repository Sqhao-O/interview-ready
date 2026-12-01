#!/usr/bin/env python3
"""Deterministic structural and spoken-layer checks for prepare-interview-pack Markdown output."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


def strip_fenced_code_blocks(text: str) -> list[tuple[int, str]]:
    """Return (1-based line_number, line) pairs outside fenced code blocks."""
    result: list[tuple[int, str]] = []
    in_fence = False
    fence_marker = ""
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker and re.match(rf"^{re.escape(marker)}{{3,}}\s*$", stripped):
                in_fence = False
                fence_marker = ""
            continue
        if not in_fence:
            result.append((line_number, line))
    return result


def contains(text: str, patterns: list[str]) -> bool:
    plain = "\n".join(line for _, line in strip_fenced_code_blocks(text))
    return any(re.search(pattern, plain, re.I | re.M) for pattern in patterns)


def section(text: str, heading_patterns: list[str]) -> str:
    lines = [line for _, line in strip_fenced_code_blocks(text)]
    start = None
    level = None
    for index, line in enumerate(lines):
        match = re.match(r"^(#+)\s+(.+)$", line)
        if match and any(re.search(pattern, match.group(2), re.I) for pattern in heading_patterns):
            start = index + 1
            level = len(match.group(1))
            break
    if start is None:
        return ""
    end = len(lines)
    for index in range(start, len(lines)):
        match = re.match(r"^(#+)\s+", lines[index])
        if match and len(match.group(1)) <= level:
            end = index
            break
    return "\n".join(lines[start:end])


def find_spoken_provenance_leaks(text: str) -> list[tuple[int, str]]:
    """Find analyst-facing provenance, narrator, or internal status language inside blockquoted speech."""
    patterns = [
        r"简历(?:中|里)?(?:记录|显示|写着|能确认|提到)",
        r"(?:根据|按照)(?:我的|这份|上述)?(?:简历|材料|文档|资料|笔记)",
        r"(?:工作)?(?:资料|材料|文档|笔记)(?:中|里)?(?:记录|显示|表明|证明|能证明|提到|写着|指出)",
        r"现有简历",
        r"文中(?:提到|指出|说明|写到)",
        r"候选人(?:可以|应该|需要)(?:回答|这样说|表述)",
        r"`(?:Verified|Candidate-confirmed|General-knowledge|Derived-safe|Confirm|Conflict|Inference|Do not use)`",
        r"\baccording to (?:my |the )?(?:resume|cv|notes|document|material)\b",
        r"\bthe (?:resume|document|material|notes) (?:shows|records|states|proves)\b",
    ]
    combined = re.compile("|".join(f"(?:{pattern})" for pattern in patterns), re.I)
    leaks: list[tuple[int, str]] = []
    for line_number, line in strip_fenced_code_blocks(text):
        if re.match(r"^\s*>", line) and combined.search(line):
            leaks.append((line_number, line.lstrip("> ").strip()))
    return leaks


def find_spoken_style_warnings(text: str) -> list[tuple[int, str, str]]:
    """Detect outline lists or written-summary phrasing inside blockquoted spoken answers."""
    outline_re = re.compile(r"^\s*>\s*(?:[-*•]\s+|\d+[.、．)]\s+)")
    written_re = re.compile(
        r"综上所述|本文(?:主要|介绍|总结|探讨)|如下所示|如下图|见上表|以下为|in summary,\s+this document",
        re.I,
    )
    findings: list[tuple[int, str, str]] = []
    for line_number, line in strip_fenced_code_blocks(text):
        if not re.match(r"^\s*>", line):
            continue
        cleaned = line.lstrip("> ").strip()
        if outline_re.match(line):
            findings.append((line_number, "outline-list", cleaned))
        elif written_re.search(cleaned):
            findings.append((line_number, "written-style", cleaned))
    return findings


def find_duplicate_major_headings(text: str) -> list[str]:
    """Return repeated level-one or level-two headings after light normalization."""
    seen: dict[str, int] = {}
    duplicates: list[str] = []
    for _, line in strip_fenced_code_blocks(text):
        match = re.match(r"^(#{1,2})\s+(.+)$", line)
        if not match:
            continue
        heading = re.sub(r"\s*\{[^}]+\}\s*$", "", match.group(2)).strip().casefold()
        seen[heading] = seen.get(heading, 0) + 1
        if seen[heading] == 2:
            duplicates.append(match.group(2).strip())
    return duplicates


def extract_questions(text: str) -> list[dict[str, object]]:
    """Extract numbered technical interview questions and inspect 题目讲解, spoken answers, and optional follow-ups."""
    qa_scope = section(
        text,
        [
            r"面试问题.*(?:答案|回答)",
            r"问题与.*回答",
            r"高概率.*问题",
            r"技术.*问答",
            r"questions.*answers",
            r"interview questions",
        ],
    )
    lines = qa_scope.splitlines() if qa_scope else [line for _, line in strip_fenced_code_blocks(text)]
    question_heading_re = re.compile(
        r"^(#{2,4})\s+(?:(?:Q\s*\d+|问题\s*\d+)(?:\s*[.、．:\-]\s*|\s+)|\d+[.、．:]\s+)(.+)$",
        re.I,
    )
    explanation_re = re.compile(
        r"^\s*(?:[-*]\s+)?(?:\*{0,2}|#{3,6}\s*)(?:题目讲解|解题思路|答题思路|答题讲解|why\s+this\s+answer|explanation)(?:\*{0,2})\s*[:：]?\s*(.*)$",
        re.I,
    )
    followup_re = re.compile(
        r"^\s*(?:[-*]\s+)?(?:\*{0,2}|#{3,6}\s*)(?:延伸追问|可能追问|常见追问|高频追问|follow-?ups?)(?:\*{0,2})(?:\s|[:：（(]|$)",
        re.I,
    )
    label_boundary_re = re.compile(
        r"^\s*(?:[-*]\s+)?(?:\*{0,2}|#{3,6}\s*)(?:答案|参考答案|口语答案|记忆脉络|延伸追问|可能追问|常见追问|高频追问|安全边界|展开方向|题型|answer|spoken\s+answer|follow-?ups?)(?:\*{0,2})(?:\s|[:：（(]|$)",
        re.I,
    )

    indices: list[tuple[int, int, str]] = []
    for idx, line in enumerate(lines):
        match = question_heading_re.match(line)
        if match:
            indices.append((idx, len(match.group(1)), match.group(0).lstrip("# ").strip()))

    questions: list[dict[str, object]] = []
    for pos, (start_idx, heading_level, title) in enumerate(indices):
        end_idx = len(lines)
        for scan in range(start_idx + 1, len(lines)):
            heading_match = re.match(r"^(#+)\s+", lines[scan])
            if heading_match and len(heading_match.group(1)) <= heading_level:
                end_idx = scan
                break
        body_lines = lines[start_idx + 1 : end_idx]

        followup_start_idx: int | None = None
        for idx, line in enumerate(body_lines):
            if not re.match(r"^\s*>", line) and followup_re.match(line):
                followup_start_idx = idx
                break

        main_lines = body_lines[:followup_start_idx] if followup_start_idx is not None else body_lines
        followup_lines = body_lines[followup_start_idx:] if followup_start_idx is not None else []

        first_quote_idx: int | None = None
        for idx, line in enumerate(main_lines):
            if re.match(r"^\s*>", line):
                first_quote_idx = idx
                break

        first_explanation_idx: int | None = None
        explanation_parts: list[str] = []
        for idx, line in enumerate(main_lines):
            if re.match(r"^\s*>", line):
                continue
            exp_match = explanation_re.match(line)
            if exp_match:
                first_explanation_idx = idx
                inline_text = exp_match.group(1).strip()
                if inline_text:
                    explanation_parts.append(inline_text)
                for cont in main_lines[idx + 1 :]:
                    stripped = cont.strip()
                    if not stripped:
                        if explanation_parts:
                            break
                        continue
                    if re.match(r"^\s*>", cont) or label_boundary_re.match(cont):
                        break
                    explanation_parts.append(stripped)
                break

        explanation_text = " ".join(explanation_parts).strip()
        explanation_cjk = len(re.findall(r"[\u4e00-\u9fff]", explanation_text))
        explanation_chars = len(re.sub(r"\s+", "", explanation_text))
        explanation_words = len(re.findall(r"[A-Za-z0-9_'-]+", explanation_text))

        spoken_lines = [
            re.sub(r"^\s*>\s?", "", line).strip()
            for line in main_lines
            if re.match(r"^\s*>", line)
        ]
        spoken_text = " ".join(part for part in spoken_lines if part).strip()
        non_ws_len = len(re.sub(r"\s+", "", spoken_text))
        word_count = len(re.findall(r"[A-Za-z0-9_'-]+", spoken_text))
        is_p0 = bool(re.search(r"(?:\[|\(|（|\b)P0(?:\]|\)|）|\b)", title, re.I))

        has_followup = followup_start_idx is not None
        followup_spoken_lines = [
            re.sub(r"^\s*>\s?", "", line).strip()
            for line in followup_lines
            if re.match(r"^\s*>", line)
        ]
        followup_has_spoken_answer = bool(" ".join(part for part in followup_spoken_lines if part).strip())

        questions.append(
            {
                "title": title,
                "is_p0": is_p0,
                "has_explanation": bool(explanation_text),
                "explanation_before_answer": (
                    first_explanation_idx is not None
                    and first_quote_idx is not None
                    and first_explanation_idx < first_quote_idx
                ),
                "explanation_chars": explanation_chars,
                "explanation_words": explanation_words,
                "explanation_is_cjk": explanation_cjk >= 20,
                "has_spoken_answer": bool(spoken_text),
                "spoken_chars": non_ws_len,
                "spoken_words": word_count,
                "has_followup": has_followup,
                "followup_has_spoken_answer": followup_has_spoken_answer,
            }
        )
    return questions


def load_topics(path: Path) -> list[tuple[str, list[str]]]:
    """Load topic or project names from JSON or a one-item-per-line text file."""
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
        if isinstance(data, dict):
            data = data.get("topics") or data.get("projects") or []
        if not isinstance(data, list):
            raise ValueError("manifest JSON must be a list or contain a topics/projects list")
        items: list[tuple[str, list[str]]] = []
        for item in data:
            if isinstance(item, str):
                items.append((item.strip(), []))
            elif isinstance(item, dict) and isinstance(item.get("name"), str):
                aliases = item.get("aliases", [])
                if not isinstance(aliases, list) or not all(isinstance(alias, str) for alias in aliases):
                    raise ValueError("each item aliases field must be a list of strings")
                items.append((item["name"].strip(), [alias.strip() for alias in aliases]))
            else:
                raise ValueError("each manifest item must be a string or an object with name")
        return [(name, aliases) for name, aliases in items if name]
    return [
        (line.strip(), [])
        for line in raw.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


def validate_topic_coverage(
    text: str, items: list[tuple[str, list[str]]]
) -> tuple[list[str], int]:
    """Require every manifest topic/project to have an explicit disposition in the coverage ledger."""
    target = section(
        text,
        [
            r"(?:知识点|主题|项目).*(?:覆盖|清单|分层)",
            r"覆盖清单",
            r"(?:topic|project|knowledge).*coverage",
            r"coverage ledger",
        ],
    )
    if not target:
        return ["missing topic/project coverage ledger"], 0

    disposition = re.compile(r"\bP[012]\b|\bExcluded\b|排除", re.I)
    lines = target.splitlines()
    errors: list[str] = []
    covered = 0
    for name, aliases in items:
        candidates = [name, *aliases]
        matching = [
            line
            for line in lines
            if any(candidate and candidate.casefold() in line.casefold() for candidate in candidates)
        ]
        if not matching:
            errors.append(f"manifest item missing from coverage ledger: {name}")
        elif not any(disposition.search(line) for line in matching):
            errors.append(f"manifest item lacks P0/P1/P2/Excluded disposition: {name}")
        else:
            covered += 1
    return errors, covered


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", type=Path, help="Path to the generated Markdown Q&A pack")
    parser.add_argument(
        "--min-questions",
        type=int,
        default=1,
        help="Minimum number of numbered technical interview questions required (default: 1)",
    )
    parser.add_argument(
        "--topics",
        "--resume-projects",
        dest="topics",
        type=Path,
        help="JSON manifest or one-item-per-line text file for topic/project coverage checks",
    )
    parser.add_argument(
        "--has-project-material",
        action="store_true",
        help="Check that a fact-boundary / confirmation section is included for resume/project inputs",
    )
    parser.add_argument(
        "--require-followups",
        action="store_true",
        help="Verify that optional high-probability follow-up questions (延伸追问) have been added",
    )
    parser.add_argument("--json", action="store_true", help="Print validation result as JSON")
    args = parser.parse_args()

    if not args.pack.is_file():
        print(f"ERROR: file not found: {args.pack}", file=sys.stderr)
        return 2

    text = args.pack.read_text(encoding="utf-8")
    errors: list[str] = []
    warnings: list[str] = []

    topic_count = 0
    topic_covered = 0
    if args.topics:
        if not args.topics.is_file():
            errors.append(f"topic/project manifest not found: {args.topics}")
        else:
            try:
                manifest_items = load_topics(args.topics)
                topic_count = len(manifest_items)
                if not manifest_items:
                    errors.append("topic/project manifest contains no items")
                else:
                    coverage_errors, topic_covered = validate_topic_coverage(text, manifest_items)
                    errors.extend(coverage_errors)
            except (ValueError, json.JSONDecodeError) as exc:
                errors.append(f"invalid topic/project manifest: {exc}")
    else:
        has_ledger = contains(
            text,
            [r"(?:知识点|主题|项目).*(?:覆盖|清单|分层)", r"覆盖清单", r"coverage ledger"],
        )
        if not has_ledger:
            warnings.append("missing topic/project coverage ledger near the top")

    provenance_leaks = find_spoken_provenance_leaks(text)
    if provenance_leaks:
        preview = "; ".join(
            f"line {line_number}: {line[:90]}" for line_number, line in provenance_leaks[:5]
        )
        errors.append(
            f"{len(provenance_leaks)} spoken passage(s) expose source provenance, narrator phrasing, or claim status; {preview}"
        )

    style_warnings = find_spoken_style_warnings(text)
    if style_warnings:
        outline_count = sum(1 for _, kind, _ in style_warnings if kind == "outline-list")
        written_count = sum(1 for _, kind, _ in style_warnings if kind == "written-style")
        if outline_count:
            outline_items = [
                f"line {ln}: {snippet[:60]}"
                for ln, kind, snippet in style_warnings
                if kind == "outline-list"
            ][:3]
            preview = "; ".join(outline_items)
            warnings.append(
                f"{outline_count} spoken blockquote line(s) use bullet/numbered list formatting instead of natural prose; {preview}"
            )
        if written_count:
            written_items = [
                f"line {ln}: {snippet[:60]}"
                for ln, kind, snippet in style_warnings
                if kind == "written-style"
            ][:3]
            preview = "; ".join(written_items)
            warnings.append(
                f"{written_count} spoken blockquote line(s) contain written-summary phrasing; {preview}"
            )

    duplicate_headings = find_duplicate_major_headings(text)
    if duplicate_headings:
        errors.append(
            "duplicate major heading(s) should be merged: " + ", ".join(duplicate_headings)
        )

    questions = extract_questions(text)
    question_count = len(questions)
    if question_count < args.min_questions:
        errors.append(
            f"only {question_count} numbered technical question(s); need at least {args.min_questions}"
        )

    missing_explanation = [q["title"] for q in questions if not q["has_explanation"]]
    if missing_explanation:
        preview = "; ".join(str(title) for title in missing_explanation[:5])
        errors.append(
            f"{len(missing_explanation)} question(s) lack a 题目讲解 explanation: {preview}"
        )

    wrong_order = [
        q["title"]
        for q in questions
        if q["has_explanation"] and q["has_spoken_answer"] and not q["explanation_before_answer"]
    ]
    if wrong_order:
        preview = "; ".join(str(title) for title in wrong_order[:5])
        errors.append(
            f"{len(wrong_order)} question(s) place 题目讲解 after the spoken answer instead of before it: {preview}"
        )

    long_explanation = [
        q["title"]
        for q in questions
        if q["has_explanation"]
        and (
            (q["explanation_is_cjk"] and int(q["explanation_chars"]) > 260)
            or (not q["explanation_is_cjk"] and int(q["explanation_words"]) > 160)
        )
    ]
    if long_explanation:
        preview = "; ".join(str(title) for title in long_explanation[:5])
        warnings.append(
            f"{len(long_explanation)} 题目讲解 section(s) look overly long (keep concise, ~60-140 chars): {preview}"
        )

    missing_spoken = [q["title"] for q in questions if not q["has_spoken_answer"]]
    if missing_spoken:
        preview = "; ".join(str(title) for title in missing_spoken[:5])
        errors.append(
            f"{len(missing_spoken)} question(s) lack a blockquoted spoken answer: {preview}"
        )

    short_spoken = [
        q["title"]
        for q in questions
        if q["has_spoken_answer"] and int(q["spoken_chars"]) < 35 and int(q["spoken_words"]) < 20
    ]
    if short_spoken:
        preview = "; ".join(str(title) for title in short_spoken[:5])
        warnings.append(
            f"{len(short_spoken)} spoken answer(s) look very short and may be outlines: {preview}"
        )

    p0_questions = [q for q in questions if q["is_p0"]]
    followup_questions = [q for q in questions if q["has_followup"]]
    if args.require_followups and questions and not followup_questions:
        warnings.append(
            "follow-up flag set, but no high-probability questions include follow-ups (延伸追问)"
        )

    followups_missing_spoken = [
        q["title"] for q in followup_questions if not q["followup_has_spoken_answer"]
    ]
    if followups_missing_spoken:
        preview = "; ".join(str(title) for title in followups_missing_spoken[:5])
        warnings.append(
            f"{len(followups_missing_spoken)} follow-up section(s) lack a blockquoted spoken answer: {preview}"
        )

    if args.has_project_material:
        has_fact_boundary = contains(
            text,
            [r"事实边界", r"待确认清单", r"待候选人", r"fact boundar", r"confirm before speaking"],
        )
        if not has_fact_boundary:
            warnings.append(
                "project/resume material flag set, but no fact-boundary or confirmation section was found"
            )

    if not contains(text, [r"目标岗位", r"面试岗位", r"target role", r"target position"]):
        warnings.append("missing target role (目标岗位) in pack metadata")

    if not contains(text, [r"最后更新", r"last updated"]):
        warnings.append("missing last-updated date")

    result = {
        "file": str(args.pack),
        "passed": not errors,
        "question_count": question_count,
        "p0_question_count": len(p0_questions),
        "explanation_count": sum(1 for q in questions if q["has_explanation"]),
        "spoken_answer_count": sum(1 for q in questions if q["has_spoken_answer"]),
        "followup_question_count": len(followup_questions),
        "topic_count": topic_count,
        "topic_covered": topic_covered,
        "errors": errors,
        "warnings": warnings,
    }

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("PASS" if not errors else "FAIL")
        for item in errors:
            print(f"ERROR: {item}")
        for item in warnings:
            print(f"WARNING: {item}")
        print(
            f"Questions: {question_count} "
            f"(explanations: {result['explanation_count']}, "
            f"spoken answers: {result['spoken_answer_count']}, "
            f"P0: {len(p0_questions)}, "
            f"with follow-ups: {result['followup_question_count']})"
        )
        if args.topics:
            print(f"Topics/Projects: {topic_covered}/{topic_count} covered")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
