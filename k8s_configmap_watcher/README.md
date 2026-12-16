# `k8s_configmap_watcher`

ROS 2 node keeping the parameters of a target ROS 2 node in sync with a ROS 2 parameters file in a Kubernetes ConfigMap

## Nodes

### `k8s_configmap_watcher`

Keeps the parameters of a ROS 2 node (target ROS node) in sync with a ROS 2 parameters file in a Kubernetes ConfigMap. The watcher compares the parameters of the target ROS node in the ConfigMap with its current parameters and sets the differing parameters atomically. With `watch`, every change of the ConfigMap reported by the Kubernetes watch API is compared immediately; without a working watch, the watcher compares in every `period`. For details on when and how the watcher compares, and on its structured log lines (`[EVAL]`) for evaluation, see [doc/IMPLEMENTATION.md](../doc/IMPLEMENTATION.md).

- The ROS 2 parameters file in the ConfigMap has to contain the name of the target ROS node as top-level key (with or without leading slash, e.g., `/namespace/node_name:`). Wildcards such as `/**:` are not supported.
- The watcher accesses the Kubernetes cluster with the first available cluster configuration: the file `cluster_config`, the file(s) in the environment variable `KUBECONFIG`, the in-cluster configuration of its service account (inside a Kubernetes pod) or `~/.kube/config`. It needs the RBAC verbs `get` and `watch` on `configmaps` (without `watch`, it compares in every `period`). For running the watcher in a Kubernetes pod, see [Access to the Kubernetes API](../doc/IMPLEMENTATION.md#access-to-the-kubernetes-api).
- The watcher reaches the target ROS node via its parameter services:

| Service | Type | Description |
| --- | --- | --- |
| `/<target_ros_node>/get_parameters` | `rcl_interfaces/srv/GetParameters` | Getting the current parameters of the target ROS node |
| `/<target_ros_node>/list_parameters` | `rcl_interfaces/srv/ListParameters` | Getting the declared parameters of the target ROS node (if it does not allow undeclared parameters) |
| `/<target_ros_node>/set_parameters_atomically` | `rcl_interfaces/srv/SetParametersAtomically` | Setting parameters of the target ROS node at runtime |

#### Parameters

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `cluster_config` | `string` | - | Kubernetes cluster configuration file (absolute or relative to the working directory); if empty, the environment variable KUBECONFIG, the in-cluster configuration (inside a Kubernetes pod) or ~/.kube/config is used |
| `namespace` | `string` | `default` | Kubernetes namespace to watch |
| `configmap_name` | `string` | - | Name of the ConfigMap to watch |
| `ros_params_file_name` | `string` | - | Name of the ROS 2 parameters file in the ConfigMap to watch |
| `target_ros_node` | `string` | - | Name of the ROS 2 node to update parameters for (also contained in the ROS 2 parameters file) |
| `period` | `float` | `1.0` | Period to check whether the target ROS node is available and, without a working watch, to compare the ConfigMap with its parameters |
| `watch` | `bool` | `true` | Whether to watch the ConfigMap (Kubernetes watch API) and compare every change immediately |
| `resync_period` | `float` | `10.0` | With a working watch: period to compare the ConfigMap with the parameters of the target ROS node without a change (e.g., for a missed event or a restarted target ROS node) |

## Launch Files

### [`k8s_configmap_watcher_launch.py`](launch/k8s_configmap_watcher_launch.py)

| Argument | Default | Description |
| --- | --- | --- |
| `name` | `"k8s_configmap_watcher"` | node name |
| `namespace` | `""` | node namespace |
| `params` | `os.path.join(get_package_share_directory("k8s_configmap_watcher"), "config", "params.yml")` | path to parameter file |
| `log_level` | `"info"` | ROS logging level (debug, info, warn, error, fatal) |
| `use_sim_time` | `"false"` | use simulation clock |
