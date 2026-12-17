from itertools import combinations

import pytest
from sentry_kafka_schemas import SchemaNotFound, get_codec, get_topic, iter_examples
from sentry_kafka_schemas.codecs import ValidationError


def test_get_topic() -> None:
    topic_name = "snuba-queries"
    topic_data = get_topic(topic_name)
    assert topic_data["topic_creation_config"] == {
        "compression.type": "lz4",
        "max.message.bytes": "50000000",
        "message.timestamp.type": "LogAppendTime",
        "retention.ms": "86400000",
    }

    assert topic_data["enforced_partition_count"] is None

    assert get_topic("snuba-commit-log")["enforced_partition_count"] == 1


def test_get_schema() -> None:
    topic_name = "snuba-queries"

    with pytest.raises(SchemaNotFound):
        get_codec("non_existent_topic")

    with pytest.raises(SchemaNotFound):
        get_codec(topic_name, 1000)

    assert get_codec(topic_name) is not None
    assert get_codec(topic_name, 1) is not None
    assert get_codec(topic_name, 1) == get_codec(topic_name, 1)


def test_bytes_in_ingest_monitors_codec() -> None:
    # preventing a regression since this msgpack contains `bytes` values
    payload = b'\x87\xa4type\xa8check_in\xacmessage_type\xa8check_in\xa7payload\xc4\xa9{"check_in_id":"cafecafecafecafe","monitor_slug":"some-monitor-slug","status":"in_progress","environment":"SANDBOX","contexts":{"trace":{"trace_id":"deadbeefdeadbeef"}}}\xaastart_time\xceg\x91(\xc0\xa3sdk\xb4sentry.python/2.19.0\xaaproject_id\xce\x00\x01\x86\x9f\xaeretention_days\x1e'
    codec = get_codec("ingest-monitors")
    # should not crash!
    codec.decode(payload)


ATTRIBUTION_FIELDS = ("attribution_id", "run_group_id", "run_id")


def _llm_proxy_cost_example(filename: str) -> dict[str, object]:
    examples = iter_examples("snuba-llm-proxy-cost", version=1)
    return next(dict(example.load()) for example in examples if example.path.name == filename)


@pytest.fixture
def automation_call() -> dict[str, object]:
    return _llm_proxy_cost_example("automation-call.json")


def _assert_cost_round_trip(event: dict[str, object]) -> None:
    codec = get_codec("snuba-llm-proxy-cost", version=1)
    assert codec.decode(codec.encode(event.copy())) == event


def test_llm_proxy_cost_legacy() -> None:
    _assert_cost_round_trip(_llm_proxy_cost_example("autofix-call.json"))


@pytest.mark.parametrize(
    "omitted",
    [
        fields
        for size in range(len(ATTRIBUTION_FIELDS) + 1)
        for fields in combinations(ATTRIBUTION_FIELDS, size)
    ],
)
def test_llm_proxy_cost_optional_ids(
    automation_call: dict[str, object], omitted: tuple[str, ...]
) -> None:
    for field in omitted:
        del automation_call[field]
    _assert_cost_round_trip(automation_call)


def test_llm_proxy_cost_standalone_run() -> None:
    call = _llm_proxy_cost_example("autofix-call.json")
    call["run_group_id"] = call["run_id"] = "019f1d8c-de18-73b1-87a1-685c6e1af602"
    _assert_cost_round_trip(call)


def test_llm_proxy_cost_id_formats(automation_call: dict[str, object]) -> None:
    automation_call["attribution_id"] = "Da701D36-cf95-5BA4-81e8-ACf40db79863"
    automation_call["run_id"] = "019F1d8C-DE18-73b1-87A1-685c6e1af602"
    automation_call["litellm_call_id"] = "provider-call-42"
    _assert_cost_round_trip(automation_call)


@pytest.mark.parametrize("field", ATTRIBUTION_FIELDS)
@pytest.mark.parametrize(
    "value", ["00000000-0000-0000-0000-000000000000", "Da701D36cf955BA481e8ACf40db79863"]
)
def test_llm_proxy_cost_valid_id(
    automation_call: dict[str, object], field: str, value: str
) -> None:
    automation_call[field] = value
    _assert_cost_round_trip(automation_call)


@pytest.mark.parametrize("field", ATTRIBUTION_FIELDS)
@pytest.mark.parametrize(
    "value",
    [
        None,
        42,
        "",
        "da701d36cf955ba481e8acf40db7986g",
        "da701d36cf955ba481e8acf40db79863\n",
        "da701d36cf95-5ba4-81e8-acf40db79863",
        "da701d3-6cf95-5ba4-81e8-acf40db79863",
        "da701d36-cf95-5ba4-81e8-acf40db7986g",
        "da701d36-cf95-5ba4-81e8-acf40db79863\n",
    ],
)
def test_llm_proxy_cost_invalid_id(
    automation_call: dict[str, object], field: str, value: object
) -> None:
    automation_call[field] = value
    with pytest.raises(ValidationError):
        get_codec("snuba-llm-proxy-cost", version=1).validate(automation_call)


def test_llm_proxy_cost_requires_total_cost(automation_call: dict[str, object]) -> None:
    del automation_call["total_cost_usd"]
    with pytest.raises(ValidationError):
        get_codec("snuba-llm-proxy-cost", version=1).validate(automation_call)


def test_llm_proxy_cost_rejects_undeclared_id(automation_call: dict[str, object]) -> None:
    automation_call["automation_run_id"] = automation_call["run_id"]
    with pytest.raises(ValidationError):
        get_codec("snuba-llm-proxy-cost", version=1).validate(automation_call)
