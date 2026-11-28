"""Failure dispositions cannot pass the acceptance command as empty matches."""

import pytest

from examples.three_state.verify import scored


@pytest.mark.parametrize(
    "result",
    [
        dict(
            status="failed",
            failure_code="n06_failed",
            execution_outcome="object_rule_matching",
            objects=[],
        ),
        dict(
            status="succeeded",
            failure_code=None,
            execution_outcome="clean_frame",
            objects=[],
        ),
    ],
)
def test_successful_scoring_requires_its_formal_disposition(result):
    with pytest.raises(ValueError, match="expected successful scoring"):
        scored(result, {})
