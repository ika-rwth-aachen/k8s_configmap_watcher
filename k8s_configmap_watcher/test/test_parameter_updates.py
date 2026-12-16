# Copyright Institute for Automotive Engineering (ika), RWTH Aachen University
# SPDX-License-Identifier: Apache-2.0

"""Unit tests of the parameters which the watcher sets so that the target ROS node matches the ConfigMap"""

from types import SimpleNamespace
from unittest.mock import MagicMock

from k8s_configmap_watcher.k8s_configmap_watcher import K8sConfigMapWatcherNode, to_python
from rcl_interfaces.msg import ParameterType as T
from rcl_interfaces.msg import ParameterValue


def make_watcher(configmap_parameter_names=(), undeclared_parameter_names=()):
    """Returns a stand-in for the watcher node with the state used by 'get_parameter_updates' (no ROS, no Kubernetes)"""
    logger = MagicMock()
    return SimpleNamespace(
        target_ros_node="target",
        configmap_parameter_names=set(configmap_parameter_names),
        undeclared_parameter_names=set(undeclared_parameter_names),
        get_logger=lambda: logger,
    )


def get_updates(watcher, config, current):
    """Returns the parameter updates as {name: (type, value)}"""
    updates = K8sConfigMapWatcherNode.get_parameter_updates(watcher, config, current)
    return {parameter.name: (parameter.value.type, to_python(parameter.value)) for parameter in updates}


def double(value):
    """Returns a double ParameterValue"""
    return ParameterValue(type=T.PARAMETER_DOUBLE, double_value=value)


def string_array(value):
    """Returns a string array ParameterValue"""
    return ParameterValue(type=T.PARAMETER_STRING_ARRAY, string_array_value=value)


def test_unchanged_parameters_are_not_set():
    """Parameters with the same value in the ConfigMap and in the target ROS node are not set"""
    watcher = make_watcher({"a"})
    assert get_updates(watcher, {"a": 1.0}, {"a": double(1.0)}) == {}
    assert get_updates(watcher, {"a": 1}, {"a": double(1.0)}) == {}


def test_changed_parameters_keep_their_type():
    """Changed parameters are set with the current type of the parameter in the target ROS node"""
    watcher = make_watcher({"a", "b"})
    updates = get_updates(watcher, {"a": 2, "b": []}, {"a": double(1.0), "b": string_array(["x"])})
    assert updates == {"a": (T.PARAMETER_DOUBLE, 2.0), "b": (T.PARAMETER_STRING_ARRAY, [])}


def test_unset_parameters_get_inferred_type():
    """Parameters which are not set in the target ROS node (which allows undeclared parameters) get the inferred type"""
    watcher = make_watcher({"a"})
    assert get_updates(watcher, {"a": "x"}, {"a": ParameterValue()}) == {"a": (T.PARAMETER_STRING, "x")}


def test_undeclared_parameters_are_skipped():
    """Parameters which the target ROS node does not declare are skipped with a warning"""
    watcher = make_watcher({"a", "b"}, undeclared_parameter_names={"b"})
    assert get_updates(watcher, {"a": 2.0, "b": 1}, {"a": double(1.0), "b": ParameterValue()}) == {"a": (T.PARAMETER_DOUBLE, 2.0)}
    watcher.get_logger().warn.assert_called_once()


def test_parameters_without_type_are_skipped():
    """Parameters whose type can neither be kept nor inferred (e.g., a new empty list) are skipped with a warning"""
    watcher = make_watcher({"a"})
    assert get_updates(watcher, {"a": []}, {"a": ParameterValue()}) == {}
    watcher.get_logger().warn.assert_called_once()


def test_removed_arrays_are_emptied():
    """Arrays removed from the ConfigMap are set to an empty array of their type and stay known"""
    watcher = make_watcher({"a", "b"})
    updates = get_updates(watcher, {"a": 1.0}, {"a": double(1.0), "b": string_array(["x"])})
    assert updates == {"b": (T.PARAMETER_STRING_ARRAY, [])}
    assert watcher.configmap_parameter_names == {"a", "b"}


def test_removed_empty_arrays_are_not_set():
    """Arrays removed from the ConfigMap which are already empty are not set"""
    watcher = make_watcher({"a", "b"})
    assert get_updates(watcher, {"a": 1.0}, {"a": double(1.0), "b": string_array([])}) == {}


def test_removed_non_arrays_keep_their_value():
    """Parameters other than arrays removed from the ConfigMap keep their value and are forgotten"""
    watcher = make_watcher({"a", "b"})
    assert get_updates(watcher, {"a": 1.0}, {"a": double(1.0), "b": double(5.0)}) == {}
    assert watcher.configmap_parameter_names == {"a"}
