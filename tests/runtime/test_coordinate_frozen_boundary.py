"""Coordinate archives never widen the frozen fact and decision inputs."""

import pytest
from pydantic import ValidationError

from jimu.contracts import (
    AssetVersionRef,
    CompiledRuleFieldDependency,
    FinalFactSnapshot,
    IndexedEvidence,
    N06RequestContext,
    ObservationFactEvidenceRef,
    ResolvedFactRef,
    RuleQuestionScope,
)
from jimu.runtime.ast_engine import evaluate_rule
from jimu.runtime.comparator import compare_target
from jimu.runtime.n06_ranking import validate_n06_output
from tests.ast_samples import EVALUATION, compiled, fact, field, observation, snapshot
from tests.samples import ast_summary, comparison_inputs, sample_context, sample_jev


def test_old_fact_and_ast_paths_reject_global_even_with_unvalidated_models():
    old = fact("flag", "KNOWN", True)
    ref = old.fact_ref.model_dump() | {"scope": "GLOBAL", "target_instance_id": None}
    with pytest.raises(ValidationError):
        ResolvedFactRef.model_validate(ref)
    raw_fact = old.model_dump() | {"fact_ref": ref}
    with pytest.raises(ValidationError):
        FinalFactSnapshot.model_validate(
            snapshot().model_dump() | {"facts": [raw_fact]}
        )
    ast = compiled(observation(), [field("flag")])
    dep = ast.bindings[0].dependency
    for model, data in [
        (CompiledRuleFieldDependency, dep.model_dump()),
        (RuleQuestionScope, {"question_ref": ref["question_ref"]}),
    ]:
        with pytest.raises(ValidationError):
            model.model_validate(data | {"target_scope": "GLOBAL"})
    unsafe = old.model_copy(update={"fact_ref": ResolvedFactRef.model_construct(**ref)})
    with pytest.raises(ValidationError):
        evaluate_rule(
            ast, EVALUATION, snapshot().model_copy(update={"facts": [unsafe]})
        )
    assert evaluate_rule(ast, EVALUATION, snapshot(old)).judgment.status == "TRIGGERED"


def test_old_n06_and_comparator_preserve_the_public_boundary_and_p3():
    context = sample_context()
    jev = sample_jev(context, [(1, 0.9)], 0)
    row = dict(
        source="observation",
        image_execution_id=jev.image_execution_id,
        fact_id="observation:no-global-grant",
        target_instance_id=None,
        question_ref={"asset_id": "q1", "version": "1", "content_hash": "old"},
        field_key="answer",
    )
    body = jev.model_dump()
    for ranking in (body["raw_ranking"], body["active_ranking"]):
        ranking[0]["evidence_refs"] = [row]
    body["evidence_refs"] = [row]
    with pytest.raises(ValidationError):
        type(jev).model_validate(body)
    evidence = ObservationFactEvidenceRef.model_construct(
        **(row | {"question_ref": AssetVersionRef.model_validate(row["question_ref"])})
    )
    indexed = IndexedEvidence.model_construct(evidence_index=0, evidence_ref=evidence)
    for forged in ({}, {"protocol": "n04-coordinate-shards/1"}):
        with pytest.raises(ValidationError):
            N06RequestContext.model_validate(
                context.model_dump()
                | forged
                | {"evidence_catalog": [{"evidence_index": 0, "evidence_ref": row}]}
            )
    with pytest.raises(ValidationError):
        validate_n06_output(
            '{"results":[]}', context.model_copy(update={"evidence_catalog": [indexed]})
        )
    forged_jev = jev.model_copy(
        update={
            "raw_ranking": [
                r.model_copy(update={"evidence_refs": [evidence]})
                for r in jev.raw_ranking
            ],
            "active_ranking": [
                r.model_copy(update={"evidence_refs": [evidence]})
                for r in jev.active_ranking
            ],
            "evidence_refs": [evidence],
        }
    )
    rejected = compare_target(
        **comparison_inputs(context, forged_jev, ast_summary("TRIGGERED"))
    )
    assert rejected.comparison_status == "JEV_FAILED" and rejected.topk_metrics is None
