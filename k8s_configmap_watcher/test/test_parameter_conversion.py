# Copyright Institute for Automotive Engineering (ika), RWTH Aachen University
# SPDX-License-Identifier: Apache-2.0

"""Unit tests of the conversion of values of the ROS 2 parameters file to ROS parameter values"""

import pytest
from k8s_configmap_watcher.k8s_configmap_watcher import (
    are_equal,
    convert_value,
    flatten,
    infer_type,
    to_parameter_value,
    to_python,
)
from rcl_interfaces.msg import ParameterType as T
from rcl_interfaces.msg import ParameterValue


def test_flatten_nested_parameters():
    """Nested parameters are flattened to their names, lists stay values"""
    assert flatten({"a": {"b": 1, "c": {"d": [1, 2]}}, "e": "x"}) == {"a.b": 1, "a.c.d": [1, 2], "e": "x"}


def test_flatten_empty_parameters():
    """No parameters are flattened to no parameters"""
    assert flatten({}) == {}


@pytest.mark.parametrize(
    "value, parameter_type, expected",
    [
        (True, T.PARAMETER_BOOL, True),
        (1, T.PARAMETER_BOOL, None),
        ("a", T.PARAMETER_STRING, "a"),
        (1, T.PARAMETER_STRING, None),
        (20, T.PARAMETER_INTEGER, 20),
        (1.0, T.PARAMETER_INTEGER, None),
        ("1", T.PARAMETER_INTEGER, 1),
        ("1.5", T.PARAMETER_INTEGER, None),
        (20, T.PARAMETER_DOUBLE, 20.0),
        (1.5, T.PARAMETER_DOUBLE, 1.5),
        ("1e-3", T.PARAMETER_DOUBLE, 0.001),  # read as string by PyYAML (YAML 1.1), as number by ROS 2
        ("abc", T.PARAMETER_DOUBLE, None),
        (True, T.PARAMETER_INTEGER, None),
        (True, T.PARAMETER_DOUBLE, None),
        ([True, False], T.PARAMETER_BOOL_ARRAY, [True, False]),
        ([1, 2], T.PARAMETER_INTEGER_ARRAY, [1, 2]),
        ([1, 2.5], T.PARAMETER_DOUBLE_ARRAY, [1.0, 2.5]),
        (["a", "b"], T.PARAMETER_STRING_ARRAY, ["a", "b"]),
        ([], T.PARAMETER_STRING_ARRAY, []),
        ([1, "a"], T.PARAMETER_INTEGER_ARRAY, None),
        (1, T.PARAMETER_INTEGER_ARRAY, None),
        ([1], T.PARAMETER_INTEGER, None),
    ],
)
def test_convert_value(value, parameter_type, expected):
    """Values are converted to the given parameter type if possible, otherwise None is returned"""
    # repr also compares the types, e.g. 20.0 != 20 and True != 1
    assert repr(convert_value(value, parameter_type)) == repr(expected)


@pytest.mark.parametrize(
    "value, expected",
    [
        (True, T.PARAMETER_BOOL),
        (1, T.PARAMETER_INTEGER),
        (1.5, T.PARAMETER_DOUBLE),
        ("a", T.PARAMETER_STRING),
        ([True, False], T.PARAMETER_BOOL_ARRAY),
        ([1, 2], T.PARAMETER_INTEGER_ARRAY),
        ([1, 2.5], T.PARAMETER_DOUBLE_ARRAY),
        (["a", "b"], T.PARAMETER_STRING_ARRAY),
        ([], None),
        ([1, "a"], None),
        ([True, 1], None),
        (None, None),
        ({"a": 1}, None),
    ],
)
def test_infer_type(value, expected):
    """Parameter types are inferred from values as when loading a parameters file, None if not possible"""
    assert infer_type(value) == expected


@pytest.mark.parametrize(
    "value, current_type, expected_type, expected_value",
    [
        # keeps the current type of the parameter in the target ROS node
        (20, T.PARAMETER_DOUBLE, T.PARAMETER_DOUBLE, 20.0),
        ([], T.PARAMETER_STRING_ARRAY, T.PARAMETER_STRING_ARRAY, []),
        ("1e-3", T.PARAMETER_DOUBLE, T.PARAMETER_DOUBLE, 0.001),
        # infers the type if the value cannot be converted to the current type
        ("a", T.PARAMETER_INTEGER, T.PARAMETER_STRING, "a"),
        ([1, 2], T.PARAMETER_STRING_ARRAY, T.PARAMETER_INTEGER_ARRAY, [1, 2]),
        # infers the type of a parameter which is not set in the target ROS node
        (5, T.PARAMETER_NOT_SET, T.PARAMETER_INTEGER, 5),
        ([1.5], T.PARAMETER_NOT_SET, T.PARAMETER_DOUBLE_ARRAY, [1.5]),
    ],
)
def test_to_parameter_value(value, current_type, expected_type, expected_value):
    """Values keep the current type of the parameter if possible, otherwise the type is inferred"""
    parameter_value = to_parameter_value(value, current_type)
    assert parameter_value.type == expected_type
    assert repr(to_python(parameter_value)) == repr(expected_value)


@pytest.mark.parametrize("value", [[], None, [1, "a"]])
def test_to_parameter_value_without_type(value):
    """Values whose type can neither be kept nor inferred are not converted"""
    assert to_parameter_value(value, T.PARAMETER_NOT_SET) is None


def test_to_python():
    """Python values of ParameterValues are returned, arrays as lists"""
    assert to_python(ParameterValue(type=T.PARAMETER_INTEGER, integer_value=3)) == 3
    assert to_python(ParameterValue(type=T.PARAMETER_STRING_ARRAY, string_array_value=["a"])) == ["a"]
    assert to_python(ParameterValue(type=T.PARAMETER_DOUBLE_ARRAY, double_array_value=[1.5])) == [1.5]
    assert to_python(ParameterValue()) is None


def test_are_equal():
    """Two ParameterValues are equal if they have the same type and value"""
    assert are_equal(
        ParameterValue(type=T.PARAMETER_DOUBLE, double_value=1.0), ParameterValue(type=T.PARAMETER_DOUBLE, double_value=1.0)
    )
    assert are_equal(
        ParameterValue(type=T.PARAMETER_INTEGER_ARRAY, integer_array_value=[1, 2]),
        ParameterValue(type=T.PARAMETER_INTEGER_ARRAY, integer_array_value=[1, 2]),
    )
    assert not are_equal(
        ParameterValue(type=T.PARAMETER_DOUBLE, double_value=1.0), ParameterValue(type=T.PARAMETER_DOUBLE, double_value=2.0)
    )
    assert not are_equal(
        ParameterValue(type=T.PARAMETER_DOUBLE, double_value=1.0), ParameterValue(type=T.PARAMETER_INTEGER, integer_value=1)
    )
    assert not are_equal(ParameterValue(), ParameterValue(type=T.PARAMETER_STRING, string_value=""))
