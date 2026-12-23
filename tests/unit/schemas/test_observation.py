import json

import pytest
from app.schemas.observation import AIObservation
from pydantic import ValidationError

OBS = {"category": "DOCUMENT_QUALITY", "severity": "LOW", "description": "Blurred edge", "page": 1}


def test_one_based_observation() -> None:
    obs = AIObservation.model_validate_json(json.dumps(OBS))
    assert obs.page == 1
    assert obs.supporting_excerpt is None


@pytest.mark.parametrize(
    "change",
    [
        {"category": "PROVEN_FAKE"},
        {"severity": "CERTAIN"},
        {"description": "x" * 513},
        {"supporting_excerpt": " "},
        {"page": 0},
        {"page": -1},
        {"page": True},
        {"page": 1.0},
        {"page": 10000},
        {"source": "LOCAL_FILE_METADATA"},
        {"source": "DETERMINISTIC_RULE"},
        {"authenticity_score": 100},
        {"unknown": None},
    ],
)
def test_observation_limits(change: dict[str, object]) -> None:
    with pytest.raises(ValidationError) as caught:
        AIObservation.model_validate_json(json.dumps(OBS | change))
    assert caught.value.errors()[0]["loc"] == tuple(change)
