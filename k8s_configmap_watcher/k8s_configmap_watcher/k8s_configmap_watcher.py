# Copyright Institute for Automotive Engineering (ika), RWTH Aachen University
# SPDX-License-Identifier: Apache-2.0

import json
import sys
import threading
import time
from numbers import Integral, Real
from typing import Any, Optional, Union

import rclpy
import rclpy.exceptions
import yaml
from kubernetes import client
from rcl_interfaces.msg import (
    FloatingPointRange,
    IntegerRange,
    Parameter,
    ParameterDescriptor,
    ParameterType,
    ParameterValue,
    SetParametersResult,
)
from rcl_interfaces.srv import GetParameters, ListParameters, SetParametersAtomically
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node

from .kubernetes_api import KubernetesAPI

# Timeout of the calls of the parameter services of the target ROS node
SERVICE_TIMEOUT_SEC = 5.0
# Duration of one watch request of the ConfigMap (the API server ends it after this time; the watcher reconnects)
WATCH_TIMEOUT_SEC = 300
# Delay before reconnecting after the watch of the ConfigMap failed
WATCH_RETRY_DELAY_SEC = 2.0

# Prefix of the structured log lines for the evaluation
EVAL_PREFIX = "[EVAL]"

# Field of a ParameterValue by parameter type
VALUE_FIELDS = {
    ParameterType.PARAMETER_BOOL: "bool_value",
    ParameterType.PARAMETER_INTEGER: "integer_value",
    ParameterType.PARAMETER_DOUBLE: "double_value",
    ParameterType.PARAMETER_STRING: "string_value",
    ParameterType.PARAMETER_BOOL_ARRAY: "bool_array_value",
    ParameterType.PARAMETER_INTEGER_ARRAY: "integer_array_value",
    ParameterType.PARAMETER_DOUBLE_ARRAY: "double_array_value",
    ParameterType.PARAMETER_STRING_ARRAY: "string_array_value",
}
# Parameter type of the elements by array parameter type
ELEMENT_TYPES = {
    ParameterType.PARAMETER_BOOL_ARRAY: ParameterType.PARAMETER_BOOL,
    ParameterType.PARAMETER_INTEGER_ARRAY: ParameterType.PARAMETER_INTEGER,
    ParameterType.PARAMETER_DOUBLE_ARRAY: ParameterType.PARAMETER_DOUBLE,
    ParameterType.PARAMETER_STRING_ARRAY: ParameterType.PARAMETER_STRING,
}


def flatten(parameters: dict, prefix: str = "") -> dict:
    """Flattens nested ROS parameters to their names, e.g. {'a': {'b': 1}} to {'a.b': 1}"""
    flat = {}
    for key, value in parameters.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(flatten(value, f"{name}."))
        else:
            flat[name] = value
    return flat


def convert_value(value: Any, parameter_type: int) -> Optional[Any]:
    """Converts a value of the ROS parameters file to a value of the given parameter type

    Returns:
        The converted value, or None if the value cannot be converted
    """
    if parameter_type in ELEMENT_TYPES:
        if not isinstance(value, (list, tuple)):
            return None
        elements = [convert_value(element, ELEMENT_TYPES[parameter_type]) for element in value]
        return None if any(element is None for element in elements) else elements
    if parameter_type == ParameterType.PARAMETER_BOOL:
        return value if isinstance(value, bool) else None
    if parameter_type == ParameterType.PARAMETER_STRING:
        return value if isinstance(value, str) else None
    if parameter_type in (ParameterType.PARAMETER_INTEGER, ParameterType.PARAMETER_DOUBLE):
        to_number = int if parameter_type == ParameterType.PARAMETER_INTEGER else float
        if isinstance(value, bool):
            return None
        if isinstance(value, Integral) or (isinstance(value, Real) and to_number is float):
            return to_number(value)
        if isinstance(value, str):
            # YAML 1.1 (PyYAML) reads numbers like '1e-3' as strings, while ROS 2 reads them as numbers
            try:
                return to_number(value)
            except ValueError:
                return None
    return None


def infer_type(value: Any) -> Optional[int]:
    """Infers the parameter type of a value of the ROS parameters file (as ROS 2 does when loading the file)

    Returns:
        The parameter type, or None if it cannot be inferred (e.g., for an empty list)
    """
    if isinstance(value, (list, tuple)):
        element_types = {infer_type(element) for element in value}
        if element_types == {ParameterType.PARAMETER_BOOL}:
            return ParameterType.PARAMETER_BOOL_ARRAY
        if element_types == {ParameterType.PARAMETER_INTEGER}:
            return ParameterType.PARAMETER_INTEGER_ARRAY
        if element_types and element_types <= {ParameterType.PARAMETER_INTEGER, ParameterType.PARAMETER_DOUBLE}:
            return ParameterType.PARAMETER_DOUBLE_ARRAY
        if element_types == {ParameterType.PARAMETER_STRING}:
            return ParameterType.PARAMETER_STRING_ARRAY
        return None
    if isinstance(value, bool):
        return ParameterType.PARAMETER_BOOL
    if isinstance(value, Integral):
        return ParameterType.PARAMETER_INTEGER
    if isinstance(value, Real):
        return ParameterType.PARAMETER_DOUBLE
    if isinstance(value, str):
        return ParameterType.PARAMETER_STRING
    return None


def to_parameter_value(value: Any, current_type: int) -> Optional[ParameterValue]:
    """Converts a value of the ROS parameters file to a ParameterValue

    The value keeps the current type of the parameter in the target ROS node if it can be converted to it (e.g., an
    integer for a double parameter or an empty list for a string array parameter). Otherwise, its type is inferred from
    the value.

    Returns:
        The ParameterValue, or None if the type of the value cannot be determined
    """
    for parameter_type in (current_type, infer_type(value)):
        if parameter_type not in VALUE_FIELDS:
            continue
        converted = convert_value(value, parameter_type)
        if converted is not None:
            parameter_value = ParameterValue(type=parameter_type)
            setattr(parameter_value, VALUE_FIELDS[parameter_type], converted)
            return parameter_value
    return None


def to_python(parameter_value: ParameterValue) -> Any:
    """Returns the value of a ParameterValue (None if not set)"""
    if parameter_value.type not in VALUE_FIELDS:
        return None
    value = getattr(parameter_value, VALUE_FIELDS[parameter_value.type])
    return list(value) if parameter_value.type in ELEMENT_TYPES else value


def are_equal(a: ParameterValue, b: ParameterValue) -> bool:
    """Returns whether two ParameterValues have the same type and value"""
    return a.type == b.type and to_python(a) == to_python(b)


class K8sConfigMapWatcherNode(Node):
    """Keeps the parameters of a ROS node (target ROS node) in sync with a ROS parameters file in a ConfigMap.

    The parameters in the ConfigMap are compared with the current parameters of the target
    ROS node and the differing parameters are set atomically. With 'watch', every change
    reported by the Kubernetes watch API is compared immediately; without a working watch,
    the timer compares in every 'period'.
    """

    def __init__(self):
        """Constructor"""
        super().__init__("k8s_configmap_watcher")

        self.auto_reconfigurable_params: list[str] = []
        self.cluster_config_file = self.declare_and_load_parameter(
            name="cluster_config",
            param_type=rclpy.Parameter.Type.STRING,
            description=(
                "Kubernetes cluster configuration file (absolute or relative to the working directory); if empty, the "
                "environment variable KUBECONFIG, the in-cluster configuration (inside a Kubernetes pod) or "
                "~/.kube/config is used"
            ),
            default="",
            add_to_auto_reconfigurable_params=False,
        )
        self.namespace = self.declare_and_load_parameter(
            name="namespace",
            param_type=rclpy.Parameter.Type.STRING,
            description="Kubernetes namespace to watch",
            default="default",
            add_to_auto_reconfigurable_params=False,
        )
        self.configmap_name = self.declare_and_load_parameter(
            name="configmap_name",
            param_type=rclpy.Parameter.Type.STRING,
            description="Name of the ConfigMap to watch",
            add_to_auto_reconfigurable_params=False,
            is_required=True,
        )
        self.ros_params_file_name = self.declare_and_load_parameter(
            name="ros_params_file_name",
            param_type=rclpy.Parameter.Type.STRING,
            description="Name of the ROS 2 parameters file in the ConfigMap to watch",
            add_to_auto_reconfigurable_params=False,
            is_required=True,
        )
        self.target_ros_node = self.declare_and_load_parameter(
            name="target_ros_node",
            param_type=rclpy.Parameter.Type.STRING,
            description="Name of the ROS 2 node to update parameters for (also contained in the ROS 2 parameters file)",
            add_to_auto_reconfigurable_params=False,
            is_required=True,
        )
        # Normalize: accept the node name with or without surrounding slashes.
        self.target_ros_node = self.target_ros_node.strip("/")
        self.period = self.declare_and_load_parameter(
            name="period",
            param_type=rclpy.Parameter.Type.DOUBLE,
            description=(
                "Period to check whether the target ROS node is available and, without a working watch, to compare "
                "the ConfigMap with its parameters"
            ),
            default=1.0,
            add_to_auto_reconfigurable_params=False,
        )
        self.watch = self.declare_and_load_parameter(
            name="watch",
            param_type=rclpy.Parameter.Type.BOOL,
            description="Whether to watch the ConfigMap (Kubernetes watch API) and compare every change immediately",
            default=True,
            add_to_auto_reconfigurable_params=False,
        )
        self.resync_period = self.declare_and_load_parameter(
            name="resync_period",
            param_type=rclpy.Parameter.Type.DOUBLE,
            description=(
                "With a working watch: period to compare the ConfigMap with the parameters of the target ROS node "
                "without a change (e.g., for a missed event or a restarted target ROS node)"
            ),
            default=10.0,
            add_to_auto_reconfigurable_params=False,
        )

        self.setup()

    def declare_and_load_parameter(
        self,
        name: str,
        param_type: rclpy.Parameter.Type,
        description: str,
        default: Optional[Any] = None,
        add_to_auto_reconfigurable_params: bool = True,
        is_required: bool = False,
        read_only: bool = False,
        from_value: Optional[Union[int, float]] = None,
        to_value: Optional[Union[int, float]] = None,
        step_value: Optional[Union[int, float]] = None,
        additional_constraints: str = "",
    ) -> Any:
        """Declares and loads a ROS parameter

        Args:
            name (str): name
            param_type (rclpy.Parameter.Type): parameter type
            description (str): description
            default (Optional[Any], optional): default value
            add_to_auto_reconfigurable_params (bool, optional): enable reconfiguration of parameter
            is_required (bool, optional): whether failure to load parameter will stop node
            read_only (bool, optional): set parameter to read-only
            from_value (Optional[Union[int, float]], optional): parameter range minimum
            to_value (Optional[Union[int, float]], optional): parameter range maximum
            step_value (Optional[Union[int, float]], optional): parameter range step
            additional_constraints (str, optional): additional constraints description

        Returns:
            Any: parameter value
        """

        # declare parameter
        param_desc = ParameterDescriptor()
        param_desc.description = description
        param_desc.additional_constraints = additional_constraints
        param_desc.read_only = read_only
        if from_value is not None and to_value is not None:
            if param_type == rclpy.Parameter.Type.INTEGER:
                value_range = IntegerRange(from_value=from_value, to_value=to_value)
                if step_value is not None:
                    value_range.step = step_value
                param_desc.integer_range = [value_range]
            elif param_type == rclpy.Parameter.Type.DOUBLE:
                value_range = FloatingPointRange(from_value=from_value, to_value=to_value)
                if step_value is not None:
                    value_range.step = step_value
                param_desc.floating_point_range = [value_range]
            else:
                self.get_logger().warn(f"Parameter type of parameter '{name}' does not support specifying a range")
        self.declare_parameter(name, param_type, param_desc)

        # load parameter
        try:
            param = self.get_parameter(name).value
            self.get_logger().info(f"Loaded parameter '{name}': {param}")
        except rclpy.exceptions.ParameterUninitializedException:
            if is_required:
                self.get_logger().fatal(f"Missing required parameter '{name}', exiting")
                raise SystemExit(1)
            else:
                self.get_logger().warn(f"Missing parameter '{name}', using default value: {default}")
                param = default
                self.set_parameters([rclpy.Parameter(name=name, value=param)])

        # add parameter to auto-reconfigurable parameters
        if add_to_auto_reconfigurable_params:
            self.auto_reconfigurable_params.append(name)

        return param

    def parameters_callback(self, parameters: list[rclpy.Parameter]) -> SetParametersResult:
        """Handles reconfiguration when a parameter value is changed

        Args:
            parameters (list[rclpy.Parameter]): parameters

        Returns:
            SetParametersResult: parameter change result
        """

        for param in parameters:
            if param.name in self.auto_reconfigurable_params:
                setattr(self, param.name, param.value)
                self.get_logger().info(f"Reconfigured parameter '{param.name}' to: {param.value}")

        result = SetParametersResult()
        result.successful = True

        return result

    def setup(self):
        """Sets up the Kubernetes API, the parameter service clients, the timer and the watch of the ConfigMap"""

        # callback for dynamic parameter configuration
        self.add_on_set_parameters_callback(self.parameters_callback)

        try:
            self.kubernetes_api = KubernetesAPI(self.cluster_config_file)
        except Exception as e:
            self.get_logger().fatal(f"Cannot access the Kubernetes cluster: {e}")
            sys.exit(1)
        self.get_logger().info(f"Accessing the Kubernetes cluster with the {self.kubernetes_api.cluster_config_source}.")
        try:
            initial_config, _ = self.load_flattened_configmap()
        except Exception as e:
            self.get_logger().fatal(f"Failed to load initial configuration: {e}")
            sys.exit(1)

        # Names of the parameters seen in the ConfigMap, to detect removed parameters (removed parameters which are
        # no arrays are forgotten, as they keep their value)
        self.configmap_parameter_names: set[str] = set(initial_config or {})
        # Parameters which are not declared by the target ROS node, if it does not allow undeclared parameters
        self.undeclared_parameter_names: set[str] = set()
        # Last parameter update which failed (only logged once while it keeps failing)
        self.failed_update: Optional[str] = None
        # Since when the parameter services of the target ROS node are unavailable (wall time in ns; None while they
        # are available). Starts with the start of the watcher.
        self.target_unavailable_since_ns: Optional[int] = time.time_ns()

        # The service calls block the timer callback until the response is received, so the responses are processed
        # in a separate callback group by another thread of the MultiThreadedExecutor
        service_callback_group = ReentrantCallbackGroup()
        self.get_parameters_client = self.create_client(
            GetParameters, f"/{self.target_ros_node}/get_parameters", callback_group=service_callback_group
        )
        self.list_parameters_client = self.create_client(
            ListParameters, f"/{self.target_ros_node}/list_parameters", callback_group=service_callback_group
        )
        self.set_parameters_client = self.create_client(
            SetParametersAtomically,
            f"/{self.target_ros_node}/set_parameters_atomically",
            callback_group=service_callback_group,
        )

        # State of the synchronization: a change reported by the watch which is not compared yet, a failed
        # comparison or update to be retried, the time of the last comparison (monotonic clock), and whether the
        # watch works (set by the watch thread)
        self.change_pending = False
        self.retry_pending = False
        self.last_sync_time: Optional[float] = None
        self.watching = False

        # Timer and guard condition (triggered by the watch thread) are in the default callback group, so that they
        # never run at the same time
        self.timer = self.create_timer(self.period, self.timer_callback)
        self.watch_guard_condition = self.create_guard_condition(self.watch_callback)
        self.watch_stop = threading.Event()
        if self.watch:
            threading.Thread(target=self.watch_configmap, name="watch_configmap", daemon=True).start()

        self.get_logger().info(
            f"Watching ConfigMap '{self.configmap_name}' for node '/{self.target_ros_node}'. Initial configuration: "
            f"{initial_config}"
        )

    def log_eval(self, event: str, **fields: Any) -> None:
        """Logs a structured log line for the evaluation at level INFO

        The line consists of '[EVAL]' followed by one JSON object on the same line, e.g.
        '[EVAL] {"event": "watcher_parameters_set", "configmap_name": ..., "wall_time_ns": ...}'. All lines contain the
        ConfigMap ('configmap_name', 'namespace') and the target ROS node; 'wall_time_ns' (time of the event, system
        clock, ns since the epoch) defaults to the current time.

        Args:
            event: Name of the event, e.g. 'watcher_parameters_set'
            **fields: Further keys of the JSON object
        """
        record = {
            "event": event,
            "configmap_name": self.configmap_name,
            "namespace": self.namespace,
            "target_ros_node": f"/{self.target_ros_node}",
            **fields,
        }
        record.setdefault("wall_time_ns", time.time_ns())
        self.get_logger().info(f"{EVAL_PREFIX} {json.dumps(record, default=str)}")

    def load_flattened_configmap(self) -> tuple[Optional[dict], Optional[str]]:
        """Loads the ROS parameters of the target ROS node from the ConfigMap

        Returns:
            Parameters by name (nested parameters flattened, e.g. 'a.b'), or None if the ConfigMap does not exist, and
            the resource version of the ConfigMap (None if it does not exist)
        """
        try:
            configmap = self.kubernetes_api.read_configmap(self.configmap_name, self.namespace)
        except client.exceptions.ApiException as e:
            if e.status == 404:
                # ConfigMap does not exist (yet): pick it up once it appears.
                self.get_logger().warn(
                    f"ConfigMap '{self.configmap_name}' not found in namespace '{self.namespace}'; waiting until it appears.",
                    throttle_duration_sec=10.0,
                )
                return None, None
            raise
        configmap_data = configmap.data
        # An empty ConfigMap yields data=None; a populated one may not contain our file.
        if not configmap_data or self.ros_params_file_name not in configmap_data:
            available = list(configmap_data.keys()) if configmap_data else []
            raise KeyError(
                f"Parameters file '{self.ros_params_file_name}' not found in ConfigMap "
                f"'{self.configmap_name}' (namespace '{self.namespace}'). Available files: {available}"
            )
        ros_params_file_content = configmap_data[self.ros_params_file_name]
        parsed = yaml.safe_load(ros_params_file_content)
        for key in (self.target_ros_node, "/" + self.target_ros_node):
            if key in parsed:
                data_dict = parsed[key]["ros__parameters"]
                break
        else:
            raise KeyError(
                f"Node '{self.target_ros_node}' not found in '{self.ros_params_file_name}'. "
                f"Available top-level keys: {list(parsed.keys())}"
            )
        return flatten(data_dict or {}), configmap.metadata.resource_version

    def call_service(self, service_client, request):
        """Calls a parameter service of the target ROS node (blocking)

        Raises:
            TimeoutError: If no response is received within SERVICE_TIMEOUT_SEC
        """
        response = service_client.call(request, timeout_sec=SERVICE_TIMEOUT_SEC)
        if response is None:
            raise TimeoutError(f"No response from {service_client.srv_name} within {SERVICE_TIMEOUT_SEC} s")
        return response

    def list_declared_parameters(self) -> set[str]:
        """Returns the names of all declared parameters of the target ROS node"""
        return set(
            self.call_service(
                self.list_parameters_client,
                ListParameters.Request(prefixes=[], depth=ListParameters.Request.DEPTH_RECURSIVE),
            ).result.names
        )

    def get_target_parameters(self, names: list[str]) -> dict[str, ParameterValue]:
        """Gets the current values of parameters of the target ROS node

        A node which does not allow undeclared parameters returns no values at all if one of the requested parameters is
        undeclared (and logs a warning), so such parameters are remembered ('undeclared_parameter_names') and not
        requested again; whether they are declared meanwhile is checked via ListParameters.

        Returns:
            Values by parameter name (type PARAMETER_NOT_SET for undeclared parameters)
        """
        self.undeclared_parameter_names &= set(names)
        if self.undeclared_parameter_names:
            self.undeclared_parameter_names -= self.list_declared_parameters()
        names_to_get = [name for name in names if name not in self.undeclared_parameter_names]
        response = self.call_service(self.get_parameters_client, GetParameters.Request(names=names_to_get))
        if len(response.values) != len(names_to_get):
            declared_names = self.list_declared_parameters()
            self.undeclared_parameter_names.update(name for name in names_to_get if name not in declared_names)
            names_to_get = [name for name in names_to_get if name in declared_names]
            response = self.call_service(self.get_parameters_client, GetParameters.Request(names=names_to_get))
            if len(response.values) != len(names_to_get):
                raise RuntimeError(
                    f"Expected {len(names_to_get)} values from {self.get_parameters_client.srv_name}, "
                    f"got {len(response.values)}"
                )
        values = {name: ParameterValue() for name in names}
        values.update(zip(names_to_get, response.values))
        return values

    def get_parameter_updates(self, config: dict, current: dict[str, ParameterValue]) -> list[Parameter]:
        """Returns the parameters to set so that the target ROS node matches the ConfigMap

        Args:
            config: Parameters in the ConfigMap by name
            current: Current values of the parameters of the target ROS node by name (also of removed parameters)
        """
        updates = []
        for name, value in sorted(config.items()):
            current_value = current[name]
            if name in self.undeclared_parameter_names:
                self.get_logger().warn(
                    f"Parameter '{name}' is not declared by node '/{self.target_ros_node}', which does not allow "
                    "undeclared parameters; skipping it.",
                    throttle_duration_sec=60.0,
                )
                continue
            parameter_value = to_parameter_value(value, current_value.type)
            if parameter_value is None:
                self.get_logger().warn(
                    f"Cannot determine the parameter type of '{name}' (value {value!r}); skipping it.",
                    throttle_duration_sec=60.0,
                )
                continue
            if not are_equal(parameter_value, current_value):
                updates.append(Parameter(name=name, value=parameter_value))

        # Parameters removed from the ConfigMap: arrays are set to an empty array of their type. They stay known, so
        # that they are emptied again if the target ROS node restarts with an outdated parameters file.
        for name in sorted(self.configmap_parameter_names - set(config)):
            current_value = current[name]
            if current_value.type in ELEMENT_TYPES:
                if to_python(current_value):
                    updates.append(Parameter(name=name, value=ParameterValue(type=current_value.type)))
            else:
                self.configmap_parameter_names.discard(name)
                self.get_logger().info(
                    f"Parameter '{name}' was removed from the ConfigMap; it is no array, so it keeps its value."
                )
        return updates

    def destroy_node(self):
        """Stops the watch thread (at its next event or reconnect) and destroys the node"""
        self.watch_stop.set()
        return super().destroy_node()

    def watch_configmap(self) -> None:
        """Watches the ConfigMap (Kubernetes watch API, runs in a separate thread)

        Triggers a comparison for every change via the guard condition. Reconnects when the API server ends the watch.
        After an error, the watch starts again with the current ConfigMap (event 'ADDED', i.e. one comparison), so no
        change is missed; until then, the timer compares in every period. If watching ConfigMaps is not allowed (RBAC),
        the thread ends and the timer keeps comparing in every period.
        """
        resource_version = None
        error_logged = False
        while not self.watch_stop.is_set():
            try:
                for event in self.kubernetes_api.watch_configmap(
                    self.configmap_name, self.namespace, resource_version, WATCH_TIMEOUT_SEC
                ):
                    if self.watch_stop.is_set():
                        return
                    if event["type"] == "BOOKMARK":
                        # Not deserialized by the client: the raw object only carries the newer resource version
                        metadata = event["object"].get("metadata") or {}
                        resource_version = metadata.get("resourceVersion") or resource_version
                        continue
                    resource_version = event["object"].metadata.resource_version
                    if not self.watching:
                        self.watching = True
                        error_logged = False
                        self.get_logger().info(f"Watching ConfigMap '{self.configmap_name}' for changes (Kubernetes watch API).")
                    if event["type"] == "DELETED":
                        # Nothing to compare (e.g., the service and the watcher are being uninstalled); a new
                        # ConfigMap arrives as 'ADDED'
                        continue
                    self.change_pending = True
                    self.watch_guard_condition.trigger()
                continue  # watch ended by the API server: reconnect from the last resource version
            except client.exceptions.ApiException as e:
                if e.status == 410:
                    # Resource version too old: start again with the current ConfigMap
                    resource_version = None
                    continue
                if e.status == 403:
                    self.watching = False
                    self.get_logger().warn(
                        f"Not allowed to watch ConfigMap '{self.configmap_name}' ({e.status} {e.reason}); comparing "
                        f"in every period ({self.period} s) instead."
                    )
                    return
                error = f"{e.status} {e.reason}"
            except Exception as e:
                error = f"{type(e).__name__}: {e}"
            # Error (e.g., a broken connection): compare in every period until the watch works again
            self.watching = False
            resource_version = None
            if not error_logged:
                self.get_logger().warn(
                    f"Watching ConfigMap '{self.configmap_name}' failed ({error}); comparing in every period until "
                    "the watch works again."
                )
                error_logged = True
            self.watch_stop.wait(WATCH_RETRY_DELAY_SEC)

    def are_target_services_ready(self) -> bool:
        """Checks whether the parameter services of the target ROS node are available (no service call)

        Logs the structured line 'watcher_target_available' when they become available.
        """
        if not all(
            service_client.service_is_ready()
            for service_client in (self.get_parameters_client, self.list_parameters_client, self.set_parameters_client)
        ):
            if self.target_unavailable_since_ns is None:
                self.target_unavailable_since_ns = time.time_ns()
            self.get_logger().info(
                f"Waiting for the parameter services of node '/{self.target_ros_node}'.", throttle_duration_sec=5.0
            )
            return False
        if self.target_unavailable_since_ns is not None:
            # Structured log line for the evaluation: the target ROS node is reachable (after the start of the watcher,
            # or again after its parameter services were unavailable, e.g. because it restarted)
            now_ns = time.time_ns()
            self.log_eval(
                "watcher_target_available",
                start_wall_time_ns=self.target_unavailable_since_ns,
                duration_s=(now_ns - self.target_unavailable_since_ns) / 1e9,
                wall_time_ns=now_ns,
            )
            self.target_unavailable_since_ns = None
        return True

    def timer_callback(self):
        """Checks whether the target ROS node is available and compares the ConfigMap with its parameters if needed"""
        became_available = self.target_unavailable_since_ns is not None
        if not self.are_target_services_ready():
            return
        if became_available:
            trigger = "target_available"
        elif self.change_pending:
            trigger = "watch"  # change reported while the target ROS node was unavailable
        elif self.retry_pending:
            trigger = "retry"
        elif not self.watching:
            trigger = "poll"
        elif self.last_sync_time is None or time.monotonic() - self.last_sync_time >= self.resync_period:
            trigger = "resync"
        else:
            return
        self.synchronize(trigger)

    def watch_callback(self):
        """Compares the ConfigMap with the parameters of the target ROS node after a change reported by the watch

        If the target ROS node is unavailable, the change is compared as soon as it becomes available (timer).
        """
        if not self.change_pending:
            return  # already compared by the timer
        became_available = self.target_unavailable_since_ns is not None
        if self.are_target_services_ready():
            self.synchronize("target_available" if became_available else "watch")

    def synchronize(self, trigger: str) -> None:
        """Compares the ConfigMap with the parameters of the target ROS node and sets the differing parameters

        Args:
            trigger: Reason for the comparison ('watch', 'target_available', 'retry', 'poll' or 'resync'; key
                'trigger' of the structured log line 'watcher_parameters_set')
        """
        # Changes reported from now on lead to another comparison
        self.change_pending = False
        self.retry_pending = False
        self.last_sync_time = time.monotonic()
        start_wall_time_ns = time.time_ns()
        try:
            config, resource_version = self.load_flattened_configmap()
        except Exception as e:
            # Keep the watcher alive on transient errors (e.g. ConfigMap briefly malformed); retry on the next tick.
            self.get_logger().error(f"Failed to read ConfigMap, skipping this cycle: {e}")
            self.retry_pending = True
            return
        if config is None:
            return
        self.configmap_parameter_names.update(config)

        try:
            current = self.get_target_parameters(sorted(self.configmap_parameter_names))
            updates = self.get_parameter_updates(config, current)
            if not updates:
                self.failed_update = None
                return
            update = ", ".join(f"{p.name}={to_python(p.value)!r}" for p in updates)
            is_retry = update == self.failed_update
            if not is_retry:
                self.get_logger().info(f"Setting parameters: {update}")
            response = self.call_service(self.set_parameters_client, SetParametersAtomically.Request(parameters=updates))
        except Exception as e:
            self.get_logger().error(
                f"Failed to synchronize the parameters of node '/{self.target_ros_node}', retrying: {e}",
                throttle_duration_sec=10.0,
            )
            self.retry_pending = True
            return
        # Structured log line for the evaluation: parameters set in the target ROS node (once per update while the
        # same update keeps failing)
        if response.result.successful or not is_retry:
            end_wall_time_ns = time.time_ns()
            self.log_eval(
                "watcher_parameters_set",
                configmap_resource_version=resource_version,
                parameters={p.name: to_python(p.value) for p in updates},
                succeeded=response.result.successful,
                reason=response.result.reason,
                trigger=trigger,
                start_wall_time_ns=start_wall_time_ns,
                duration_s=(end_wall_time_ns - start_wall_time_ns) / 1e9,
                wall_time_ns=end_wall_time_ns,
            )
        if response.result.successful:
            self.failed_update = None
            self.get_logger().info("Setting parameters successful.")
        else:
            self.failed_update = update
            self.retry_pending = True
            self.get_logger().warn(
                f"Setting parameters not successful, retrying: {response.result.reason}", throttle_duration_sec=10.0
            )


def main():
    """Runs the node with a multi-threaded executor"""
    rclpy.init()
    node = K8sConfigMapWatcherNode()
    executor = MultiThreadedExecutor()
    executor.add_node(node)
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
