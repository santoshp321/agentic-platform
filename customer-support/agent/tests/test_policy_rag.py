from __future__ import annotations

import re
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest
from docx import Document

from customer_support_agent.policy_rag import (
    DEFAULT_POLICY_PATH,
    EMBEDDING_MODEL,
    OllamaEmbeddings,
    PolicyIndex,
    PolicyNotIndexedError,
    StalePolicyIndexError,
    extract_policy_chunks,
)


class PolicyQuestionTestEmbeddings:
    """Small deterministic semantic stand-in for pipeline/relevance tests."""

    model_name = "policy-question-test-double"
    feature_names = ("window_30", "window_14", "personal_care", "final_sale", "damage_extension", "refund_time", "refund_failure")

    def embed(self, texts: list[str]) -> list[list[float]]:
        result = []
        for text in texts:
            value = re.sub(r"[^a-z0-9]+", " ", text.lower())
            words = set(value.split())
            features = [
                "30" in words and ("day" in words or "days" in words),
                "14" in words and ("day" in words or "days" in words),
                "personal" in words and "care" in words,
                "final" in words and "sale" in words,
                bool(words.intersection({"damaged", "damage", "defective"})) and "extend" in words,
                "refund" in words and (("business" in words and bool(words.intersection({"day", "days"}))) or "long" in words),
                "refund" in words and bool(words.intersection({"fail", "fails", "failed", "failure"})),
            ]
            result.append([float(item) for item in features])
        return result


@pytest.fixture
def policy_path() -> Path:
    return DEFAULT_POLICY_PATH


def test_ollama_client_uses_configured_environment_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_HOST", "http://windows-host:11434")

    with patch("customer_support_agent.policy_rag.Client") as client:
        OllamaEmbeddings()

    client.assert_called_once_with(host="http://windows-host:11434", timeout=30)


def test_ollama_client_uses_sdk_local_default_when_host_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_HOST", raising=False)

    with patch("customer_support_agent.policy_rag.Client") as client:
        OllamaEmbeddings()

    client.assert_called_once_with(host=None, timeout=30)


def test_extracts_headings_prose_and_labelled_table_rows(policy_path: Path) -> None:
    chunks = extract_policy_chunks(policy_path)
    content = "\n".join(chunk.text for chunk in chunks)

    assert any(chunk.section_title == "1. General return rules" for chunk in chunks)
    assert "Return window: 14 calendar days" in content
    assert "Product type: FINAL SALE" in content
    assert "The expected processing period is up to five business days" in content
    assert all(len(chunk.document_hash) == 64 for chunk in chunks)
    assert len({chunk.chunk_id for chunk in chunks}) == len(chunks)


@pytest.mark.parametrize(
    ("question", "expected_section", "expected_text"),
    [
        ("If delivered December 1, through what date can I request a 30-day return?", "10. Policy examples for date calculation", "through December 31, inclusive"),
        ("How long is the personal care return window?", "2. Product-specific eligibility", "14 calendar days"),
        ("Is a final sale product eligible for a return?", "2. Product-specific eligibility", "FINAL SALE"),
        ("Does a damaged reason extend the return window?", "3. Damaged or defective products", "do not change"),
        ("How long can refund processing take, and what if it fails?", "6. Refund processing", "five business days"),
    ],
)
def test_policy_questions_retrieve_expected_sections(
    tmp_path: Path, policy_path: Path, question: str, expected_section: str, expected_text: str
) -> None:
    index = PolicyIndex(tmp_path / "chroma", PolicyQuestionTestEmbeddings())
    index.ingest(policy_path)

    results = index.search(question, policy_path, limit=3)

    assert any(item.section_title == expected_section and expected_text.lower() in item.text.lower() for item in results)
    assert all(item.document_hash == results[0].document_hash for item in results)


def test_ingestion_is_idempotent_and_records_source_version(tmp_path: Path, policy_path: Path) -> None:
    index = PolicyIndex(tmp_path / "chroma", PolicyQuestionTestEmbeddings())
    first = index.ingest(policy_path)
    count = index.collection.count()
    second = index.ingest(policy_path)

    assert index.collection.count() == count == len(first)
    assert [chunk.chunk_id for chunk in first] == [chunk.chunk_id for chunk in second]
    assert {chunk.document_hash for chunk in second} == {first[0].document_hash}


def test_changed_policy_requires_reindex_and_updates_hash(tmp_path: Path, policy_path: Path) -> None:
    changed_policy = tmp_path / "return-policy.docx"
    shutil.copy2(policy_path, changed_policy)
    index = PolicyIndex(tmp_path / "chroma", PolicyQuestionTestEmbeddings())
    index.ingest(changed_policy)
    document = Document(changed_policy)
    document.paragraphs[0].text += " Revised source."
    document.save(changed_policy)

    with pytest.raises(StalePolicyIndexError):
        index.search("What is the return window?", changed_policy)

    chunks = index.ingest(changed_policy)
    assert index.search("What is the return window?", changed_policy)
    assert chunks[0].document_hash != extract_policy_chunks(policy_path)[0].document_hash


def test_search_requires_an_index_and_valid_query(tmp_path: Path, policy_path: Path) -> None:
    index = PolicyIndex(tmp_path / "chroma", PolicyQuestionTestEmbeddings())
    with pytest.raises(PolicyNotIndexedError):
        index.search("What is the return window?", policy_path)
    with pytest.raises(ValueError):
        index.search(" ", policy_path)
    with pytest.raises(ValueError):
        index.search("return window", policy_path, limit=11)


def test_actual_policy_questions_with_ollama_when_available(tmp_path: Path, policy_path: Path) -> None:
    embeddings = OllamaEmbeddings()
    try:
        embeddings.embed(["Check that the approved embedding model is available."])
    except Exception as error:
        pytest.skip(f"Local Ollama model {EMBEDDING_MODEL} is not available: {error}")

    index = PolicyIndex(tmp_path / "chroma", embeddings)
    index.ingest(policy_path)
    cases = [
        ("If delivered December 1, through what date can I request a 30-day return?", "10. Policy examples for date calculation"),
        ("How long is the personal care return window?", "2. Product-specific eligibility"),
        ("Is a final sale product eligible for a return?", "2. Product-specific eligibility"),
        ("Does a damaged reason extend the return window?", "3. Damaged or defective products"),
        ("How long can refund processing take, and what if it fails?", "6. Refund processing"),
    ]
    for question, expected_section in cases:
        results = index.search(question, policy_path, limit=3)
        assert any(result.section_title == expected_section for result in results), question
