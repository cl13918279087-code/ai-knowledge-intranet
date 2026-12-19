# -*- coding: utf-8 -*-
"""评测执行器：指标口径与门禁退出码。

口径错了比没工具更糟——一个恒为 1.0 的 Recall 会让所有人以为检索没问题。
"""
import json
import sys

import pytest

sys.path.insert(0, "tools")
import run_eval as R  # noqa: E402


CORPUS = {
    "doc-onboarding": "新员工入职流程：报到当天领取工牌，完成账号开通与安全培训。",
    "doc-expense": "差旅报销标准：市内交通每日上限 80 元，住宿按城市分级报销。",
    "doc-leave": "年假申请需提前三个工作日在系统提交，由直属主管审批。",
}


@pytest.fixture()
def corpus_dir(tmp_path):
    for name, text in CORPUS.items():
        (tmp_path / (name + ".txt")).write_text(text, encoding="utf-8", newline="\n")
    return tmp_path


@pytest.fixture()
def cases_ok(tmp_path):
    data = [
        {"id": "c1", "question": "入职要办什么", "expected_docs": ["doc-onboarding"]},
        {"id": "c2", "question": "差旅住宿怎么报销", "expected_docs": ["doc-expense"]},
        {"id": "c3", "question": "年假提前几天", "expected_docs": ["doc-leave"]},
        {"id": "c4", "question": "食堂几点开饭", "expect_no_source": True},
    ]
    p = tmp_path / "cases.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8", newline="\n")
    return str(p)


def _run(argv):
    return R.main(argv)


def test_local_mode_reports_real_metrics(corpus_dir, cases_ok, tmp_path):
    out = tmp_path / "out.json"
    code = _run(["--cases", cases_ok, "--corpus", str(corpus_dir), "--json", str(out)])
    assert code == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["total"] == 4
    assert res["mode"] == "local"
    assert res["corpus_docs"] == 3
    # 三条事实型都应命中；无依据那条不该命中任何文档
    assert res["recall_at_k"] == 1.0
    assert res["mrr_at_k"] == 1.0
    assert res["no_source_free_rate"] == 1.0
    # Recall/MRR 的分母只算"应能答出"的用例，无来源用例只单独汇报
    assert res["answerable"] == 3
    assert res["no_source_cases"] == 1


def test_recall_counts_partial_hits(corpus_dir, tmp_path):
    cases = tmp_path / "c.json"
    cases.write_text(
        json.dumps(
            [
                {
                    "id": "multi",
                    "question": "入职 报销",
                    "expected_docs": ["doc-onboarding", "doc-expense", "doc-leave"],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
        newline="\n",
    )
    out = tmp_path / "o.json"
    assert _run(["--cases", str(cases), "--corpus", str(corpus_dir),
                 "--top-k", "2", "--json", str(out)]) == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    # 前 2 命中 2 条，共期望 3 条 → 2/3
    assert res["recall_at_k"] == pytest.approx(2 / 3, abs=1e-4)


def test_gate_fails_when_recall_below_threshold(corpus_dir, tmp_path):
    cases = tmp_path / "c.json"
    cases.write_text(
        json.dumps([{"id": "x", "question": "火星基地选址",
                     "expected_docs": ["doc-leave"]}], ensure_ascii=False),
        encoding="utf-8",
        newline="\n",
    )
    assert _run(["--cases", str(cases), "--corpus", str(corpus_dir),
                 "--min-recall", "0.5"]) == 1


def test_no_source_case_reports_when_irrelevant_docs_returned(corpus_dir, tmp_path):
    """库里没有答案却返回了文档，属于编造风险，必须判失败。"""
    cases = tmp_path / "c.json"
    cases.write_text(
        json.dumps([{"id": "r", "question": "入职", "expect_no_source": True}],
                   ensure_ascii=False),
        encoding="utf-8",
        newline="\n",
    )
    out = tmp_path / "o.json"
    assert _run(["--cases", str(cases), "--corpus", str(corpus_dir),
                 "--json", str(out)]) == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["no_source_free_rate"] == 0.0
    assert res["cases"][0]["pass"] is False


def test_missing_corpus_is_input_error(cases_ok):
    assert _run(["--cases", cases_ok, "--corpus", "/nonexistent/dir"]) == 2


def test_local_mode_requires_corpus(cases_ok):
    assert _run(["--cases", cases_ok]) == 2


def test_empty_corpus_is_input_error(tmp_path, cases_ok):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert _run(["--cases", cases_ok, "--corpus", str(empty)]) == 2


def test_bad_case_file_is_input_error(tmp_path, corpus_dir):
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert _run(["--cases", str(bad), "--corpus", str(corpus_dir)]) == 2


def test_case_without_question_rejected(tmp_path, corpus_dir):
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps([{"id": "no-q"}]), encoding="utf-8")
    assert _run(["--cases", str(bad), "--corpus", str(corpus_dir)]) == 2


def test_documents_without_token_overlap_are_not_ranked():
    docs = [{"id": "a", "text": "报销标准"}, {"id": "b", "text": "年假审批"}]
    idx = R.BM25(docs)
    assert [h["id"] for h in idx.search("火星基地", 5)] == []


def test_generic_question_does_not_return_everything():
    """查询词只出现在一条文档里时，其他文档不应进入结果（同 bm25_search 教训）。"""
    docs = [{"id": "a", "text": "报销标准"}, {"id": "b", "text": "年假审批"}]
    idx = R.BM25(docs)
    assert [h["id"] for h in idx.search("报销", 5)] == ["a"]


def test_tokenize_handles_fullwidth_and_case():
    assert R.tokenize("ＲＥＣＡＬＬ 召回") == ["recall", "召回"]


def test_tokenize_uses_bigrams_for_chinese():
    """单字切词会让无关查询靠一个字误命中，中文必须走二元组。"""
    assert R.tokenize("食堂几点开饭") == ["食堂", "堂几", "几点", "点开", "开饭"]
    assert R.tokenize("召回") == ["召回"]
    assert R.tokenize("召") == ["召"]


def test_http_mode_builds_request(monkeypatch):
    seen = {}

    class _Resp:
        status = 200

        def read(self):
            return json.dumps({"sources": [{"doc_id": "doc-1", "score": 0.9}]}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        seen["url"] = req.full_url
        seen["auth"] = req.get_header("Authorization")
        return _Resp()

    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    search = R._http_search("http://example.net:8081", "tok", 5)
    hits = search("入职", 3)
    assert hits == [{"id": "doc-1", "score": 0.9}]
    assert seen["url"].endswith("/api/search")
    assert seen["auth"] == "Bearer tok"


def test_recall_denominator_excludes_no_source_cases(tmp_path):
    """无来源用例按 0 计入 Recall 分母，会让指标随评测集配比漂移。"""
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "doc-a.txt").write_text("报销标准说明", encoding="utf-8", newline="\n")
    cases = tmp_path / "c.json"
    cases.write_text(
        json.dumps(
            [
                {"id": "a", "question": "报销", "expected_docs": ["doc-a"]},
                *[
                    {"id": "r%d" % i, "question": "火星%d" % i, "expect_no_source": True}
                    for i in range(4)
                ],
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
        newline="\n",
    )
    out = tmp_path / "o.json"
    assert _run(["--cases", str(cases), "--corpus", str(corpus), "--json", str(out)]) == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["answerable"] == 1
    assert res["recall_at_k"] == 1.0


def test_all_no_source_cases_yield_zero_not_division_error(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "doc-a.txt").write_text("报销标准说明", encoding="utf-8", newline="\n")
    cases = tmp_path / "c.json"
    cases.write_text(
        json.dumps([{"id": "r", "question": "火星", "expect_no_source": True}],
                   ensure_ascii=False),
        encoding="utf-8",
        newline="\n",
    )
    out = tmp_path / "o.json"
    assert _run(["--cases", str(cases), "--corpus", str(corpus), "--json", str(out)]) == 0
    res = json.loads(out.read_text(encoding="utf-8"))
    assert res["answerable"] == 0
    assert res["recall_at_k"] == 0.0
    assert res["mrr_at_k"] == 0.0
