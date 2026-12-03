from pathlib import Path

from rule_anything import ingest


def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_markdown_bullets_and_sentences(tmp_path):
    p = write(tmp_path, "AGENTS.md", "# Rules\n\n- Never force-push to `main`.\n- Use tabs.\n\n"
              "Run `pytest` before every commit. This repo is nice. You should keep diffs small.\n\n"
              "```\nnever parsed inside code\n```\n")
    cl = ingest.extract(p, tmp_path)
    texts = {c.text: c.strength for c in cl}
    assert texts == {"Never force-push to `main`.": "hard", "Run `pytest` before every commit.": "hard",
                     "You should keep diffs small.": "soft"}
    assert next(c for c in cl if c.text.startswith("Never")).line == 3


def test_html_lines_point_into_source(tmp_path):
    p = write(tmp_path, "h.html", "<html><body>\n<h1>Policy</h1>\n<ul>\n<li>Refunds above $500 require approval.</li>\n"
              "</ul><script>never run me</script></body></html>")
    cl = ingest.extract(p, tmp_path)
    assert [c.text for c in cl] == ["Refunds above $500 require approval."]
    assert cl[0].line == 4


def test_openapi_descriptions(tmp_path):
    p = write(tmp_path, "api.yaml", "paths:\n  /refund:\n    post:\n      description: >-\n"
              "        The amount must not exceed the order total. It returns an id.\n")
    cl = ingest.extract(p, tmp_path)
    assert [c.text for c in cl] == ["The amount must not exceed the order total."]


def test_chinese(tmp_path):
    p = write(tmp_path, "规范.md", "- 退款超过 500 元必须经主管批准。\n- 回复尽量简短。\n- 我们的使命是服务客户。\n")
    cl = ingest.extract(p, tmp_path)
    assert [(c.text, c.strength) for c in cl] == [("退款超过 500 元必须经主管批准。", "hard"), ("回复尽量简短。", "soft")]


def test_clause_ids_stable(tmp_path):
    p = write(tmp_path, "a.md", "- Never do X.\n")
    assert ingest.extract(p, tmp_path)[0].id == ingest.clause_id("a.md", "never   do x.")
