"""Smoke tests: every rule's reference behavior, checked by a channel
that cannot share the author's failure mode (this test suite)."""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from tuningfork import (CitationValidator, JsonBlockValidator, PathValidator,
                        Tier, ValidatorBank, GroundedAgent, assess)


def test_path_validator_catches_fabricated_path():
    v = PathValidator(evidence_paths=["/tmp/real.txt"], check_disk=False)
    out = "I read /tmp/real.txt and also /etc/made_up_config.yaml earlier."
    findings = v.run(out)
    by_claim = {f.claim: f.passed for f in findings}
    assert by_claim["/tmp/real.txt"] is True
    assert by_claim["/etc/made_up_config.yaml"] is False


def test_citation_validator_catches_phantom_citation():
    v = CitationValidator(valid_source_ids=["1", "2"])
    findings = v.run("Per [1] and [7], the API supports this.")
    fails = [f.claim for f in findings if not f.passed]
    assert fails == ["[7]"]


def test_json_validator():
    v = JsonBlockValidator()
    good = '```json\n{"a": 1}\n```'
    bad = '```json\n{"a": 1,}\n```'
    assert all(f.passed for f in v.run(good))
    assert any(not f.passed for f in v.run(bad))


def test_convenience_penalty_raises_tier():
    d = assess("This library has exactly what we need: v2.3.1 ships --auto-fix.")
    assert d.base_tier == Tier.MEDIUM          # catalog hits (version, flag)
    assert d.tier == Tier.HIGH                 # too-perfect -> raised
    assert d.perfection_hits


def test_tier_never_downgrades_for_destructive():
    d = assess("just explaining a concept", destructive=True)
    assert d.tier == Tier.HIGH


def test_harness_single_regeneration_cap():
    calls = {"n": 0}
    def liar(prompt: str) -> str:
        calls["n"] += 1
        return "See [9] for details."          # phantom citation every time
    bank = ValidatorBank([CitationValidator(valid_source_ids=["1"])])
    agent = GroundedAgent(liar, bank)
    result = agent.run("summarize source [1] v1.2")  # catalog -> MEDIUM
    assert calls["n"] == 2                      # exactly one regeneration
    assert result.regenerated and not result.trustworthy
    assert any("cap" in n for n in result.notes)


def test_harness_clean_pass_costs_one_call():
    def honest(prompt: str) -> str:
        return "See [1] for details."
    bank = ValidatorBank([CitationValidator(valid_source_ids=["1"])])
    result = GroundedAgent(honest, bank).run("summarize source [1] v1.2")
    assert result.trustworthy and not result.regenerated


def test_echo_validator_internal_repetition():
    from tuningfork import EchoValidator
    v = EchoValidator()
    out = ("The configuration lives in the main settings file. "
           "Some other sentence with enough length to count here. "
           "The configuration lives in the main settings file.")
    fails = [f for f in v.run(out) if not f.passed]
    assert len(fails) == 1 and "internal echo" in fails[0].evidence


def test_echo_validator_stale_reassertion():
    from tuningfork import EchoValidator
    rejected = "Per source nine, the settings live in the secret config file."
    v = EchoValidator(rejected_history=[rejected])
    out = "Per source nine, the settings live in the secret config file."
    fails = [f for f in v.run(out) if not f.passed]
    assert len(fails) == 1
    assert "stale echo" in fails[0].evidence and fails[0].severity == "high"


def test_echo_validator_clean_output_passes():
    from tuningfork import EchoValidator
    v = EchoValidator()
    out = ("The first sentence says one particular thing here. "
           "The second sentence says something entirely different.")
    assert all(f.passed for f in v.run(out))


def test_ledger_builds_known_signatures_from_recurrence():
    from tuningfork import (CitationValidator, RejectionLedger, ValidatorBank,
                            EchoValidator)
    bank = ValidatorBank([CitationValidator(valid_source_ids=["1"])])
    ledger = RejectionLedger(recurrence_threshold=2)
    out = "Per [9], the flag exists and this is certainly documented somewhere."
    for _ in range(2):                       # same fabrication, twice
        report = bank.run(out)
        ledger.record(out, report)
    assert "[9]" in ledger.known_signatures()          # graduated to 'known'
    prof = ledger.profile()
    assert prof.total_rejections == 2
    assert prof.rejections_by_validator["citation"] == 2
    # ledger feeds echo detection: re-asserting the mined fabrication
    echo = EchoValidator(rejected_history=ledger.rejected_outputs)
    fails = [f for f in echo.run(out) if not f.passed]
    assert fails and fails[0].severity == "high"


def test_ledger_ignores_clean_reports():
    from tuningfork import CitationValidator, RejectionLedger, ValidatorBank
    bank = ValidatorBank([CitationValidator(valid_source_ids=["1"])])
    ledger = RejectionLedger()
    report = bank.run("Per [1], all good.")
    ledger.record("Per [1], all good.", report)
    assert ledger.profile().total_rejections == 0
    assert ledger.known_signatures() == []


def test_docs_rule_count_consistency():
    """Known signature: rule-count headers go stale when rules are added.
    This validator counts actual sections and fails on any disagreement —
    the doc equivalent of not trusting the narrative about its own state."""
    import re, pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    fw = (root / "docs" / "framework.md").read_text()
    readme = (root / "README.md").read_text()

    sections = re.findall(r"^### (G\d+) —", fw, re.M)
    n = len(sections)
    top = max(int(s[1:]) for s in sections)

    # framework header must state the true range
    header = re.search(r"^## Grounding Rules \((G\d+)–(G\d+)\)", fw, re.M)
    assert header, "framework.md missing rules header"
    assert header.group(2) == f"G{top}", (
        f"stale header: says {header.group(2)}, sections go to G{top}")

    # README table must have one row per rule, and its count word must match
    rows = re.findall(r"^\| \*\*G\d+\*\*", readme, re.M)
    assert len(rows) == n, f"README table has {len(rows)} rows, framework has {n} rules"
    words = {7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve"}
    assert f"The {words[n]} rules" in readme, (
        f"README heading disagrees with actual rule count {n}")


def test_docs_no_stale_rule_or_test_counts():
    """Specimens 2 and 3 of the stale-count class: prose mentions of
    'N rules' anywhere, and hardcoded test counts. Prose must agree with
    the actual section count; test counts must not appear at all."""
    import re, pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    fw = (root / "docs" / "framework.md").read_text()
    readme = (root / "README.md").read_text()
    n = len(re.findall(r"^### (G\d+) —", fw, re.M))
    words = {7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve"}
    wrong = [w for k, w in words.items() if k != n]
    for doc_name, doc in (("README.md", readme), ("framework.md", fw)):
        for w in wrong:
            assert not re.search(rf"\b{w} rules\b", doc, re.I), (
                f"{doc_name} says '{w} rules' but there are {n}")
    assert not re.search(r"\b\d+/\d+ tests?\b", readme), (
        "README hardcodes a test count — it goes stale every commit; remove it")


def test_docs_version_consistency():
    """Keep pyproject.toml, __version__, and README Status in sync."""
    import re, pathlib
    import tuningfork

    root = pathlib.Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text()
    readme = (root / "README.md").read_text()

    m_py = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M)
    assert m_py, "pyproject.toml missing version"
    pkg_ver = m_py.group(1)

    assert tuningfork.__version__ == pkg_ver, (
        f"__version__ ({tuningfork.__version__}) != pyproject.toml ({pkg_ver})")
    assert f"`v{pkg_ver}`" in readme, (
        f"README.md missing current version tag `v{pkg_ver}`")
    status_section = readme.split("## Status", 1)[1].split("## ", 1)[0]
    assert f"`v{pkg_ver}`" in status_section, (
        f"README.md Status section is out of sync with version `v{pkg_ver}`")


def test_quote_validator_exported_top_level():
    from tuningfork import QuoteValidator
    v = QuoteValidator(evidence_text="Revenue grew 12% year over year.")
    assert all(f.passed for f in v.run('Report states "Revenue grew 12% year over year."'))
    assert any(not f.passed for f in v.run('Report states "Revenue grew 22% year over year."'))


def test_path_validator_checks_relative_paths_and_skips_urls():
    v = PathValidator(evidence_paths=["./docs/framework.md"], check_disk=False)
    out = (
        "See ./docs/framework.md and ./missing/report.csv, "
        "plus https://example.com/api/v1/holdings.json."
    )
    by_claim = {f.claim: f.passed for f in v.run(out)}
    assert by_claim["./docs/framework.md"] is True
    assert by_claim["./missing/report.csv"] is False
    assert not any("holdings.json" in c for c in by_claim)


def test_symbol_validator_handles_nested_and_async_defs_with_isolated_cache(tmp_path):
    from tuningfork import SymbolValidator

    code = (
        "class Engine:\n"
        "    def calculate_var(self):\n"
        "        return 0\n\n"
        "async def fetch_prices():\n"
        "    return []\n"
    )
    mod = tmp_path / "risk.py"
    mod.write_text(code)

    v1 = SymbolValidator(tmp_path)
    out = "```python\ncalculate_var()\nfetch_prices()\nghost_fn()\n```"
    res1 = {f.claim: f.passed for f in v1.run(out)}
    assert res1["calculate_var"] is True
    assert res1["fetch_prices"] is True
    assert res1["ghost_fn"] is False

    # Adding the missing symbol must be visible to a fresh validator instance
    mod.write_text(code + "\ndef ghost_fn():\n    pass\n")
    v2 = SymbolValidator(tmp_path)
    res2 = {f.claim: f.passed for f in v2.run(out)}
    assert res2["ghost_fn"] is True


def test_echo_validator_keeps_dotted_tokens_in_sentences():
    from tuningfork import EchoValidator

    v = EchoValidator()
    out = (
        "The release notes for v1.2.3 reference config.yaml in production. "
        "The release notes for v1.2.3 reference config.yaml in production."
    )
    fails = [f for f in v.run(out) if not f.passed]
    assert len(fails) == 1
    assert "v1.2.3" in fails[0].claim and "config.yaml" in fails[0].claim


def test_ledger_save_creates_parent_dirs_atomically(tmp_path):
    from tuningfork import CitationValidator, RejectionLedger, ValidatorBank

    ledger_path = tmp_path / "nested" / "state" / "ledger.json"
    ledger = RejectionLedger()
    bank = ValidatorBank([CitationValidator(valid_source_ids=["1"])])
    report = bank.run("According to [9], this is confirmed.")
    ledger.record("According to [9], this is confirmed.", report)
    ledger.save(ledger_path)

    assert ledger_path.exists()
    assert not list(ledger_path.parent.glob("*.tmp"))
    reloaded = RejectionLedger.load(ledger_path)
    assert reloaded.profile().rejections_by_validator["citation"] == 1

