# K8s ConfigMap Watcher: Implementation

This document describes how the [K8s ConfigMap Watcher](../README.md) keeps the parameters of the target ROS node in sync with the ROS 2 parameters file in the Kubernetes ConfigMap. The watcher compares the parameters in the ConfigMap with the current parameters of the target ROS node and sets the differing parameters atomically. The parameters `cluster_config`, `namespace`, `configmap_name`, `watch`, `period` and `resync_period` mentioned below are listed in the [package README](../k8s_configmap_watcher/README.md#parameters).


## When the Watcher Compares

- With `watch` (default), a separate thread watches the ConfigMap with the Kubernetes watch API, and every change is compared immediately (not its deletion, e.g. while the service is being uninstalled; a re-created ConfigMap counts as a change). The timer (`period`) only checks whether the parameter services of the target ROS node are available (no Kubernetes request). It compares when they become available, after a failed update, and every `resync_period` (a missed event or a target ROS node that restarted unnoticed).
- While the watch does not work (e.g., broken connection; it reconnects and then starts with the current ConfigMap) or without `watch`, the timer compares in every period. If watching ConfigMaps is not allowed (RBAC: verb `watch` on `configmaps`), the watcher logs a warning and keeps comparing in every period.


## How the Watcher Compares

- The comparison is made against the target ROS node, not against an earlier version of the ConfigMap. Hence, changes are also applied if the ConfigMap changed between the start of the target ROS node and the start of the watcher, or if the target ROS node restarted with an outdated parameters file (a ConfigMap mounted via `subPath` is never updated in a running pod). A failed update is retried in the next period.
- Values keep the current type of the parameter in the target ROS node if possible (e.g., `20` for a double parameter is set as `20.0`). Otherwise, the type is inferred from the value as when loading a parameters file.
- A parameters file cannot contain empty lists, as ROS 2 cannot infer their type. Hence, an empty list is expressed by removing the parameter from the ConfigMap: an array parameter which is removed from the ConfigMap is set to an empty array of its type. Other parameters which are removed from the ConfigMap keep their value. The watcher only knows the parameters of the ConfigMap versions it has seen since its start.
- Parameters which the target ROS node does not declare are skipped if it does not allow undeclared parameters.
- Parameters which are changed by other means (e.g., `ros2 param set`) are reset to the values in the ConfigMap.


## Structured Log Lines

For evaluation (e.g., how fast changes of the ConfigMap are applied to the target ROS node), the watcher logs structured lines at level INFO: the prefix `[EVAL]` followed by one JSON object on the same line. To parse them, strip the ANSI color codes, take the text after `[EVAL] ` and parse it as JSON. Example from the [demo](../demo/demo.yml):

```text
[EVAL] {"event": "watcher_parameters_set", "configmap_name": "openads-demo-service-params", "namespace": "default", "target_ros_node": "/openads_demo_service", "configmap_resource_version": "746", "parameters": {"param": 2.0}, "succeeded": true, "reason": "", "trigger": "watch", "start_wall_time_ns": 1797349734282907042, "duration_s": 0.00492981, "wall_time_ns": 1797349734287836852}
```

| Event | When | Keys (besides `event`, `configmap_name`, `namespace`, `target_ros_node` and `wall_time_ns`, the time of the event in ns since the epoch, system clock) |
| --- | --- | --- |
| `watcher_target_available` | The parameter services of the target ROS node are available: after the start of the watcher, or again after they were unavailable (e.g., the target ROS node restarted) | `start_wall_time_ns` (start of the watcher or first period in which the services were unavailable), `duration_s` |
| `watcher_parameters_set` | Parameters were set in the target ROS node (response of `set_parameters_atomically`). A failed update is logged once while it keeps failing, its successful retry again | `configmap_resource_version` (version of the ConfigMap that was compared), `parameters` (set parameters with their new values), `succeeded`, `reason`, `trigger` (why it compared: `watch` (change reported by the watch), `target_available`, `retry`, `poll` (every period without a working watch) or `resync`), `start_wall_time_ns` (start of the comparison, i.e. reading the ConfigMap) and `duration_s` until the response |

With a working watch, `watcher_parameters_set` follows a change of the ConfigMap by the delay of the watch event plus the duration of the service calls; without it, by up to `period` more.


## Access to the Kubernetes API

- The watcher accesses the Kubernetes API with the Python client [`kubernetes`](https://pypi.org/project/kubernetes/). It is installed in the provided container images and the Dev Container, but not declared in `package.xml`, so `rosdep` does not install it. When building the package elsewhere, install it first (version as in [`docker/additional-pip-requirements.txt`](../docker/additional-pip-requirements.txt)):

    ```bash
    pip install -r docker/additional-pip-requirements.txt
    ```
- The watcher uses the first available cluster configuration, in the same order as [controller-runtime](https://pkg.go.dev/sigs.k8s.io/controller-runtime/pkg/client/config#GetConfig):
    1. the file in the parameter `cluster_config` (absolute or relative to the working directory),
    1. the file(s) in the environment variable `KUBECONFIG`,
    1. the in-cluster configuration, i.e. the token of the service account of the pod (inside a Kubernetes pod, i.e. with the environment variables `KUBERNETES_SERVICE_HOST` and `KUBERNETES_SERVICE_PORT`),
    1. `~/.kube/config`.

  A configuration which is found but cannot be loaded (e.g., a missing file in `cluster_config`) stops the watcher; it does not fall back to the next one. The log line `Accessing the Kubernetes cluster with ...` at the start names the configuration in use.
- The identity of the configuration needs the RBAC verbs `get` (reading the ConfigMap) and `watch` (Kubernetes watch API) on `configmaps` in the namespace `namespace`. Without `get`, the watcher stops at its start; without `watch`, it compares in every period (see [When the Watcher Compares](#when-the-watcher-compares)).
- Inside a Kubernetes pod, the watcher acts as the service account of the pod. The service account `default`, which a pod gets if it does not name one, has no permissions on ConfigMaps by default. Hence, create a ServiceAccount with a Role and a RoleBinding and set it as `serviceAccountName` of the pod (its token has to be mounted, i.e. not `automountServiceAccountToken: false`). Example for the ConfigMap `openads-demo-service-params` and the watcher in the namespace `default` (as in the [demo](../demo/demo.yml)):

    ```yaml
    apiVersion: v1
    kind: ServiceAccount
    metadata:
      name: k8s-configmap-watcher
      namespace: default # namespace of the watcher pod
    ---
    apiVersion: rbac.authorization.k8s.io/v1
    kind: Role
    metadata:
      name: k8s-configmap-watcher
      namespace: default # namespace of the ConfigMap (parameter 'namespace')
    rules:
      - apiGroups: [""]
        resources: ["configmaps"]
        resourceNames: ["openads-demo-service-params"] # optional: only the ConfigMap of the watcher (parameter 'configmap_name')
        verbs: ["get", "watch"]
    ---
    apiVersion: rbac.authorization.k8s.io/v1
    kind: RoleBinding
    metadata:
      name: k8s-configmap-watcher
      namespace: default # namespace of the ConfigMap (parameter 'namespace')
    subjects:
      - kind: ServiceAccount
        name: k8s-configmap-watcher
        namespace: default # namespace of the watcher pod
    roleRef:
      apiGroup: rbac.authorization.k8s.io
      kind: Role
      name: k8s-configmap-watcher
    ```

  `resourceNames` also restricts `watch`, as the watcher watches with the field selector `metadata.name=<configmap_name>`.
