import pytest

from flowguard.compiler import ParameterBinder


def test_parameter_binder_longest_match_empty_refusal_and_secret_detection() -> None:
    params = {"short_num": "100", "long_num": "10000", "password": "s3cr3t-value"}
    templated, bound = ParameterBinder.bind_value("total=10000 ref=100", params)
    assert templated == "total={{long_num}} ref={{short_num}}"
    assert set(bound) == {"long_num", "short_num"}

    assert ParameterBinder.is_secret_param("password") is True
    assert ParameterBinder.is_secret_param("api_key") is True
    assert ParameterBinder.is_secret_param("auth_token") is True
    assert ParameterBinder.is_secret_param("record_id") is False

    with pytest.raises(ValueError, match="must not be empty"):
        ParameterBinder.bind_value("abc", {"record_id": "   "})

    with pytest.raises(ValueError, match="leaked into compiled plan"):
        ParameterBinder.assert_no_secrets_leaked(
            '{"value": "s3cr3t-value"}',
            {"password": "s3cr3t-value"},
        )


def test_parameter_binder_single_pass_prevents_double_substitution() -> None:
    params = {"user": "alice", "field": "user"}
    templated, bound = ParameterBinder.bind_value("owner=alice key=user", params)
    assert templated == "owner={{user}} key={{field}}"
    assert set(bound) == {"user", "field"}
    assert ParameterBinder.substitute(templated, params) == "owner=alice key=user"
