"""Unit tests for prepare-interview-pack validate_pack.py."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from validate_pack import (
    extract_questions,
    find_duplicate_major_headings,
    find_spoken_provenance_leaks,
    find_spoken_style_warnings,
    validate_topic_coverage,
)


VALID_PACK = """# 技术面试八股与口语化参考答案

- **目标岗位**：Java 后端开发工程师
- **材料类型**：混合材料（技术笔记 + 项目经历）
- **覆盖范围**：MySQL MVCC 与订单缓存一致性
- **最后更新**：2026-12-01

## 1. 知识点与项目覆盖清单

| 主题 / 项目 | 考察维度 | 优先级 | 对应题号 | 处置与边界说明 |
| --- | --- | --- | --- | --- |
| 订单缓存一致性 | 底层原理 + 项目取舍 | P0 | Q1 | 仅陈述已确认方案 |
| MySQL MVCC | 核心原理 | P0 | Q2 | 纯技术原理深挖 |

## 2. 面试问题与口语化参考答案

### Q1. [P0] 你们订单模块里缓存和数据库一致性是怎么保证的？为什么这样选？

- **题目讲解**：面试官问这题不是想听你背四种更新策略，而是看你懂不懂高并发下读写错位为什么会产生脏数据，以及会不会在一致性和复杂度之间做取舍。所以下面直接先亮最稳妥的主流做法，再一句话解释为什么不先删缓存，最后补上失败兜底。
- **答案**：

> 我们当时采用的是先更新数据库再删缓存的方案，核心是为了把读写并发下出现脏数据的概率压到最低，同时实现复杂度团队也能接得住。具体做法是写请求先落库提交，再删除 Redis 里对应的 Key，避免先删缓存导致并发读把旧值重新回填进去。为了兜底删缓存失败的情况，我们还配了异步重试机制，同时给缓存设置合理的过期时间作为最终兜底。

- **记忆脉络**：先更库再删缓存 → 并发竞态权衡 → 失败异步重试与 TTL 兜底

### Q2. [P0] InnoDB 的 MVCC 底层是怎么实现读写不阻塞的？

- **题目讲解**：这道题本质是在考“MySQL 怎么做到边读边写还不互相卡死”。别一上来就干背三个组件，先一句话点明它解决的核心痛点（快照读不加锁），再把旧版本留痕和快照账本串成因果线，最后自然带出 RC 和 RR 的区别，逻辑一下子就活了。
- **答案**：

> MVCC 本质上是让普通快照读不用加锁就能读到一致性版本，从而避免读写互相阻塞。它底层靠隐藏字段、Undo Log 版本链和 ReadView 三块配合：每次修改行记录都会把旧版本串进 Undo Log，查询时生成 ReadView 记录活跃事务水位，然后顺着版本链找到第一个对当前事务可见的版本就行。RC 和 RR 的差别就在于每次查询都重新生成 ReadView，还是事务里第一次快照读生成后一直复用。

- **记忆脉络**：读写不阻塞目标 → 隐藏字段 + Undo Log + ReadView → RC/RR 区别

## 3. 事实边界与待确认清单

- **待候选人补充确认（Confirm）**：订单模块峰值 QPS 与异步重试最大次数。
"""

PACK_WITH_SELECTIVE_FOLLOWUP = VALID_PACK.replace(
    "- **记忆脉络**：先更库再删缓存 → 并发竞态权衡 → 失败异步重试与 TTL 兜底\n",
    """- **记忆脉络**：先更库再删缓存 → 并发竞态权衡 → 失败异步重试与 TTL 兜底

**延伸追问**（高频深挖）

**追问 1：如果在更新数据库和删缓存之间，有并发读把旧数据写入缓存怎么办？**
- **题目讲解**：面试官在测你有没有想透极端并发时序，先定性概率极低，再给进阶方案即可。
- **答案**：

> 这种情况理论上确实存在，但触发条件非常苛刻，需要读请求查完旧值后慢到比写库加删缓存整条链路还晚才回填缓存，所以线上概率极低。如果业务对一致性极其敏感，可以结合延迟双删，或者订阅数据库 binlog 异步删缓存来兜底。
""",
)


class ValidatePackTests(unittest.TestCase):
    def test_valid_default_pack_passes_without_followups(self) -> None:
        self.assertEqual(find_spoken_provenance_leaks(VALID_PACK), [])
        self.assertEqual(find_spoken_style_warnings(VALID_PACK), [])
        self.assertEqual(find_duplicate_major_headings(VALID_PACK), [])
        questions = extract_questions(VALID_PACK)
        self.assertEqual(len(questions), 2)
        self.assertTrue(all(q["has_explanation"] for q in questions))
        self.assertTrue(all(q["explanation_before_answer"] for q in questions))
        self.assertTrue(all(q["has_spoken_answer"] for q in questions))
        self.assertTrue(all(not q["has_followup"] for q in questions))
        errors, covered = validate_topic_coverage(
            VALID_PACK, [("订单缓存一致性", []), ("MySQL MVCC", [])]
        )
        self.assertEqual(errors, [])
        self.assertEqual(covered, 2)

    def test_selective_followup_pack_extracts_correctly(self) -> None:
        questions = extract_questions(PACK_WITH_SELECTIVE_FOLLOWUP)
        self.assertEqual(len(questions), 2)
        self.assertTrue(questions[0]["has_followup"])
        self.assertTrue(questions[0]["followup_has_spoken_answer"])
        self.assertFalse(questions[1]["has_followup"])
        self.assertTrue(all(q["explanation_before_answer"] for q in questions))

    def test_detects_provenance_and_status_leaks(self) -> None:
        bad = (
            "### Q1. [P0] 测试问题？\n\n"
            "- **题目讲解**：测试讲解。\n"
            "- **答案**：\n\n"
            "> 根据我的简历记录，我在项目里用了 Redis 分布式锁 `Verified`，材料显示效果很好。\n"
        )
        leaks = find_spoken_provenance_leaks(bad)
        self.assertEqual(len(leaks), 1)

    def test_detects_outline_and_written_style_in_blockquote(self) -> None:
        bad = (
            "### Q1. [P0] 测试问题？\n\n"
            "- **题目讲解**：测试讲解。\n"
            "- **答案**：\n\n"
            "> 综上所述，核心原因如下：\n"
            "> - 第一点是锁粒度\n"
            "> 1. 第二点是缓存击穿\n"
        )
        warnings = find_spoken_style_warnings(bad)
        kinds = [kind for _, kind, _ in warnings]
        self.assertIn("written-style", kinds)
        self.assertEqual(kinds.count("outline-list"), 2)

    def test_ignores_headings_and_quotes_inside_code_fences(self) -> None:
        doc = VALID_PACK + "\n```markdown\n## 1. 知识点与项目覆盖清单\n> 根据简历显示\n```\n"
        self.assertEqual(find_duplicate_major_headings(doc), [])
        self.assertEqual(find_spoken_provenance_leaks(doc), [])

    def test_fails_when_question_lacks_explanation(self) -> None:
        script = Path(__file__).resolve().parent / "validate_pack.py"
        no_explanation = (
            "# 技术面试八股与口语化参考答案\n\n"
            "- **目标岗位**：Java 后端\n"
            "- **最后更新**：2026-12-01\n\n"
            "## 2. 面试问题与口语化参考答案\n\n"
            "### Q1. [P0] Redis 为什么快？\n\n"
            "> Redis 之所以快，核心原因在于纯内存读写、基于事件循环的单线程模型避免了锁竞争和上下文切换，再加上 IO 多路复用能够高效处理大量并发连接。\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack_path = Path(tmp) / "no_exp.md"
            pack_path.write_text(no_explanation, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script), str(pack_path), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["passed"])
            self.assertTrue(
                any("lack a 题目讲解 explanation" in err for err in payload["errors"])
            )

    def test_fails_when_explanation_is_after_spoken_answer(self) -> None:
        script = Path(__file__).resolve().parent / "validate_pack.py"
        wrong_order = (
            "# 技术面试八股与口语化参考答案\n\n"
            "- **目标岗位**：Java 后端\n"
            "- **最后更新**：2026-12-01\n\n"
            "## 2. 面试问题与口语化参考答案\n\n"
            "### Q1. [P0] Redis 为什么快？\n\n"
            "> Redis 之所以快，核心原因在于纯内存读写、基于事件循环的单线程模型避免了锁竞争和上下文切换，再加上 IO 多路复用能够高效处理大量并发连接。\n\n"
            "- **题目讲解**：这道题考的是 Redis 高性能的核心原因，先给结论再拆三个底层机制。\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack_path = Path(tmp) / "wrong_order.md"
            pack_path.write_text(wrong_order, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script), str(pack_path), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["passed"])
            self.assertTrue(
                any("place 题目讲解 after the spoken answer" in err for err in payload["errors"])
            )

    def test_warns_when_explanation_is_overly_long(self) -> None:
        script = Path(__file__).resolve().parent / "validate_pack.py"
        long_exp = "面试官问这个问题主要是为了考察候选人对底层机制的理解。" * 15
        doc = VALID_PACK.replace(
            "面试官问这题不是想听你背四种更新策略，而是看你懂不懂高并发下读写错位为什么会产生脏数据，以及会不会在一致性和复杂度之间做取舍。所以下面直接先亮最稳妥的主流做法，再一句话解释为什么不先删缓存，最后补上失败兜底。",
            long_exp,
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack_path = Path(tmp) / "long_exp.md"
            pack_path.write_text(doc, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script), str(pack_path), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["passed"])
            self.assertTrue(any("overly long" in w for w in payload["warnings"]))

    def test_fails_when_question_has_no_spoken_blockquote(self) -> None:
        script = Path(__file__).resolve().parent / "validate_pack.py"
        outline_only = (
            "# 技术面试八股与口语化参考答案\n\n"
            "## 2. 面试问题与口语化参考答案\n\n"
            "### Q1. [P0] Redis 为什么快？\n\n"
            "- **题目讲解**：考的是高性能背后的核心设计。\n"
            "- 纯内存操作\n"
            "- 单线程避免上下文切换\n"
            "- IO 多路复用\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            pack_path = Path(tmp) / "outline.md"
            pack_path.write_text(outline_only, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script), str(pack_path), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertFalse(payload["passed"])
            self.assertTrue(
                any("lack a blockquoted spoken answer" in err for err in payload["errors"])
            )

    def test_warns_when_target_role_is_missing(self) -> None:
        script = Path(__file__).resolve().parent / "validate_pack.py"
        without_role = VALID_PACK.replace("- **目标岗位**：Java 后端开发工程师\n", "")
        with tempfile.TemporaryDirectory() as tmp:
            pack_path = Path(tmp) / "no_role.md"
            pack_path.write_text(without_role, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script), str(pack_path), "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["passed"])
            self.assertTrue(
                any("missing target role" in warning for warning in payload["warnings"])
            )

    def test_require_followups_flag_behavior(self) -> None:
        script = Path(__file__).resolve().parent / "validate_pack.py"
        with tempfile.TemporaryDirectory() as tmp:
            default_path = Path(tmp) / "default.md"
            default_path.write_text(VALID_PACK, encoding="utf-8")
            proc_missing = subprocess.run(
                [sys.executable, str(script), str(default_path), "--require-followups", "--json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_missing.returncode, 0)
            payload_missing = json.loads(proc_missing.stdout)
            self.assertTrue(
                any("follow-up flag set" in w for w in payload_missing["warnings"])
            )

            with_followup_path = Path(tmp) / "with_followup.md"
            with_followup_path.write_text(PACK_WITH_SELECTIVE_FOLLOWUP, encoding="utf-8")
            proc_ok = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    str(with_followup_path),
                    "--require-followups",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_ok.returncode, 0, msg=proc_ok.stderr + proc_ok.stdout)
            payload_ok = json.loads(proc_ok.stdout)
            self.assertEqual(payload_ok["errors"], [])
            self.assertEqual(payload_ok["warnings"], [])
            self.assertEqual(payload_ok["followup_question_count"], 1)

    def test_cli_end_to_end_default_mode(self) -> None:
        script = Path(__file__).resolve().parent / "validate_pack.py"
        with tempfile.TemporaryDirectory() as tmp:
            pack_path = Path(tmp) / "qa.md"
            manifest_path = Path(tmp) / "topics.json"
            pack_path.write_text(VALID_PACK, encoding="utf-8")
            manifest_path.write_text(
                json.dumps(["订单缓存一致性", "MySQL MVCC"], ensure_ascii=False),
                encoding="utf-8",
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(script),
                    str(pack_path),
                    "--min-questions",
                    "2",
                    "--topics",
                    str(manifest_path),
                    "--has-project-material",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["passed"])
            self.assertEqual(payload["question_count"], 2)
            self.assertEqual(payload["explanation_count"], 2)
            self.assertEqual(payload["followup_question_count"], 0)
            self.assertEqual(payload["topic_covered"], 2)
            self.assertEqual(payload["errors"], [])
            self.assertEqual(payload["warnings"], [])


if __name__ == "__main__":
    unittest.main()
