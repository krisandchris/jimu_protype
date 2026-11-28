"""Offline typed adapters with inspectable dispatches and controlled replies."""

import asyncio
import base64
import hashlib
import json
from collections import Counter

from jimu.contracts import (
    AdapterFailure,
    GroundingReply,
    GroundingResult,
    GroundingRow,
    ImageExecutionInput,
    ImageQualityAssessment,
    MatchedRuleSet,
    OperationalMetadata,
    QualityReply,
    RenderedRequest,
    RuleMatch,
    SceneHookReply,
    ToolOutputValue,
    ToolReply,
    TriggerReply,
    WireReply,
)
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.runtime.adapters import AdapterRegistry, InstalledSlot
from jimu.runtime.archive import MemoryExecutionArchive
from jimu.runtime.bindings import bind_deployment
from jimu.runtime.conditions import ConditionEvaluator
from jimu.runtime.orchestrator import run_image


def image():
    raw = b"deterministic image fixture"
    return ImageExecutionInput(
        image_execution_id="image/17",
        image_ref="camera/1",
        image_input_digest="sha256:" + hashlib.sha256(raw).hexdigest(),
        content_base64=base64.b64encode(raw).decode(),
        scene_ref="street",
    )


def candidate(index, score=0.91):
    return dict(
        category_index=index,
        score=score,
        reasoning="evidence",
        evidence=dict(
            visual_evidence_indices=[],
            observation_evidence_indices=[],
            tool_evidence_indices=[],
        ),
    )


def jev(index, categories=(), non=0.95):
    return dict(
        target_ref_index=index,
        ranked_categories=list(categories),
        non_violation_score=non,
    )


class Recorder(MemoryExecutionArchive):
    def __init__(self, logical_archive_id="graph-acceptance"):
        super().__init__(logical_archive_id)
        self.writes = []
        self.staged = []
        self.on_put = None
        self.on_stage = None

    async def stage_ast(self, artifact):
        self.staged.append(artifact.summary.target_instance_id)
        if self.on_stage:
            await self.on_stage(artifact)
        await super().stage_ast(artifact)

    async def put_ast(self, key, artifact):
        self.writes.append(key[1])
        if self.on_put:
            await self.on_put(key, artifact)
        return await super().put_ast(key, artifact)


class Host:
    def __init__(self, bundle=None, *, reverse=False):
        if bundle is None:
            from tests.graph_samples import graph_bundle

            bundle = graph_bundle()
        self.bundle = bundle
        self.image = image()
        self.archive = Recorder()
        self.calls = Counter()
        self.requests = []
        self.override = {}
        self.reverse = reverse
        self.operations = OperationalMetadata(
            provider_request_id="host-A", duration_ms=3.0
        )
        self.registry = self.install()
        self.bound = bind_deployment(
            self.bundle,
            expected_bundle_digest=self.bundle.bundle_hash,
            policy_lock=self.bundle.policy_lock,
            registry=self.registry,
        )
        assert hasattr(self.bound, "deployment_digest"), self.bound

    def install(self, name="fixture", revision="1", slots=None):
        rows = [
            InstalledSlot(
                b,
                ConditionEvaluator() if b.stage == "condition" else self,
                self if b.renderer_ref else None,
            )
            for b in self.bundle.engineering_manifest.graph.bindings
        ]
        return AdapterRegistry(
            name,
            revision,
            slots
            if slots is not None
            else list(reversed(rows))
            if self.reverse
            else rows,
        )

    @property
    def revision(self):
        return self.bundle.engineering_manifest.renderer_refs[0]

    def render(self, request):
        self.calls["render"] += 1
        return RenderedRequest(
            logical_request_digest=digest(request),
            renderer_ref=self.revision,
            text=canonical_bytes(request).decode(),
        )

    async def _reply(self, req, default):
        stage = req.key.stage
        self.calls[stage] += 1
        self.requests.append(req)
        fn = self.override.get(stage)
        if fn is None:
            return default
        value = fn(req, default)
        return await value if asyncio.iscoroutine(value) else value

    async def assess(self, req):
        return await self._reply(
            req,
            QualityReply(
                key=req.key,
                operations=self.operations,
                quality=ImageQualityAssessment(
                    status="accepted",
                    width=640,
                    height=480,
                    usable_area_ratio=1.0,
                    blur=0.1,
                    occlusion_ratio=0.0,
                    reasons=[],
                ),
            ),
        )

    async def select(self, req):
        matches = [
            RuleMatch(rule_ref=r.rule_ref, subject_refs=[r.applicable_subject_refs[0]])
            for r in self.bundle.rules
        ]
        return await self._reply(
            req,
            TriggerReply(
                key=req.key,
                matched=MatchedRuleSet(matches=matches),
                operations=self.operations,
            ),
        )

    async def ground(self, req):
        subject = req.logical.payload.matched.matches[0].subject_refs[0]
        rows = [
            GroundingRow(
                target_ref_index=i,
                target_instance_id="O" + str(i),
                target_kind="OBJECT",
                subject_ref=subject,
                bbox=[i, i, 10 + i, 10 + i],
                member_target_ids=[],
                visual_anchor=f"region/{i}",
                source_ref=f"ground/{i}",
            )
            for i in (0, 1)
        ]
        return await self._reply(
            req,
            GroundingReply(
                key=req.key,
                operations=self.operations,
                grounding=GroundingResult(
                    image_execution_id=req.key.image_execution_id,
                    rows=rows[::-1] if self.reverse else rows,
                ),
            ),
        )

    async def observe(self, req):
        body = req.logical.payload
        result = [
            dict(
                target_index=t.target_index,
                question_index=t.question_index,
                fields=[
                    dict(
                        field_key="visible", status="known", value=t.target_index == 0
                    ),
                    dict(field_key="state", status="known", value="moving"),
                ],
            )
            for t in body.tasks
        ]
        return await self._reply(
            req,
            WireReply(
                key=req.key,
                catalog_digest=body.question_catalog.catalog_digest,
                raw_text=json.dumps({"results": result}),
                operations=self.operations,
            ),
        )

    async def execute(self, req):
        if req.key.stage == "scene_hook":
            return await self._reply(
                req,
                SceneHookReply(key=req.key, operations=self.operations, output_refs=[]),
            )
        return await self._reply(
            req,
            ToolReply(
                key=req.key,
                operations=self.operations,
                status="succeeded",
                outputs=[ToolOutputValue(fact_key="flag", status="known", value=True)],
            ),
        )

    async def invoke(self, req):
        ctx = req.logical.payload.context
        rows = [
            jev(
                t.target_ref_index,
                [candidate(c.category_index) for c in ctx.category_catalog.entries],
                0.05 if t.target_ref_index == 0 else 1.0,
            )
            for t in ctx.target_catalog.entries
        ]
        for row in rows:
            if row["target_ref_index"] != 0:
                row["ranked_categories"] = [candidate(0, 0.65)]
        return await self._reply(
            req,
            WireReply(
                key=req.key,
                operations=self.operations,
                raw_text=json.dumps({"results": rows}),
            ),
        )

    async def run(self, **changes):
        args = dict(
            bundle=self.bundle,
            bound=self.bound,
            expected_bundle_digest=self.bundle.bundle_hash,
            policy_lock=self.bundle.policy_lock,
            registry=self.registry,
            archive=self.archive,
        )
        return await run_image(self.image, **(args | changes))


def failed(req, _reply):
    return AdapterFailure(key=req.key, failure="request_failed", retryable=False)
