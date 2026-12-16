# Copyright Institute for Automotive Engineering (ika), RWTH Aachen University
# SPDX-License-Identifier: Apache-2.0

import os
from functools import partial
from typing import Iterator, Optional

from kubernetes import client, config, watch

# Cluster configuration file used by kubectl if the environment variable KUBECONFIG is not set
DEFAULT_KUBECONFIG = os.path.join("~", ".kube", "config")


def load_cluster_config(cluster_config: str = "") -> str:
    """Loads the first available Kubernetes cluster configuration.

    Order (as in controller-runtime): the given cluster configuration file, the file(s) in the environment variable
    KUBECONFIG, the in-cluster configuration (service account of the pod, inside a Kubernetes pod) and ~/.kube/config.
    An explicitly given configuration which cannot be loaded is an error (no fallback to the next one).

    Args:
        cluster_config (str, optional): Path to a cluster configuration file (absolute or relative to the current
            working directory, '~' is expanded). Defaults to "", i.e., the next available configuration is used.

    Returns:
        str: Description of the loaded cluster configuration, e.g. for logging

    Raises:
        config.ConfigException: If no cluster configuration is found or it cannot be loaded.
    """
    default_kubeconfig = os.path.expanduser(DEFAULT_KUBECONFIG)
    if cluster_config:
        file = os.path.abspath(os.path.expanduser(cluster_config))
        source = f"cluster configuration file '{file}' (parameter 'cluster_config')"
        if not os.path.isfile(file):
            raise config.ConfigException(f"Missing {source}")
        load = partial(config.load_kube_config, config_file=file)
    elif os.environ.get("KUBECONFIG"):
        # may contain several files (separated as in PATH), which are merged as by kubectl
        source = f"cluster configuration file '{os.environ['KUBECONFIG']}' (environment variable KUBECONFIG)"
        load = partial(config.load_kube_config, config_file=os.environ["KUBECONFIG"])
    elif "KUBERNETES_SERVICE_HOST" in os.environ and "KUBERNETES_SERVICE_PORT" in os.environ:
        source = "in-cluster configuration (service account of the pod)"
        load = config.load_incluster_config
    elif os.path.isfile(default_kubeconfig):
        source = f"cluster configuration file '{default_kubeconfig}'"
        load = partial(config.load_kube_config, config_file=default_kubeconfig)
    else:
        raise config.ConfigException(
            "No cluster configuration found: neither parameter 'cluster_config' nor environment variable KUBECONFIG "
            f"set, not running in a Kubernetes pod, and no file '{default_kubeconfig}'"
        )
    try:
        load()
    except Exception as e:
        raise config.ConfigException(f"Failed to load {source}: {e}") from e
    return source


class KubernetesAPI:
    """Reads and watches ConfigMaps via the Kubernetes API"""

    def __init__(self, cluster_config: str = "") -> None:
        """Initializes the KubernetesAPI object with the first available cluster configuration (see 'load_cluster_config').

        Args:
            cluster_config (str, optional): Path to a cluster configuration file. Defaults to "", i.e., the environment
                variable KUBECONFIG, the in-cluster configuration or ~/.kube/config is used.

        Raises:
            config.ConfigException: If no cluster configuration is found or it cannot be loaded.
        """
        self.cluster_config_source = load_cluster_config(cluster_config)
        self.client_core_api = client.CoreV1Api()

    def read_configmap(self, configmap_name: str, namespace: str = "default") -> client.V1ConfigMap:
        """Reads a ConfigMap from the specified namespace, including its metadata (e.g. the resource version).

        Args:
            configmap_name (str): Name of the ConfigMap
            namespace (str, optional): Namespace of the ConfigMap. Defaults to "default".

        Returns:
            client.V1ConfigMap: ConfigMap

        Raises:
            client.exceptions.ApiException: If the ConfigMap cannot be read (e.g. status 404 if it does not exist).
                Callers are responsible for handling and logging, so that messages go through the caller's ROS logger.
        """
        return self.client_core_api.read_namespaced_config_map(configmap_name, namespace)

    def watch_configmap(
        self,
        configmap_name: str,
        namespace: str = "default",
        resource_version: Optional[str] = None,
        timeout_seconds: int = 300,
    ) -> Iterator[dict]:
        """Watches a ConfigMap (Kubernetes watch API).

        Yields an event for every change of the ConfigMap until the API server ends the watch after 'timeout_seconds'.
        Uses its own API client, so that it can run in a separate thread.

        Args:
            configmap_name (str): Name of the ConfigMap
            namespace (str, optional): Namespace of the ConfigMap. Defaults to "default".
            resource_version (str, optional): Resource version to watch from (e.g., of the last event). Defaults to
                None, i.e., the watch starts with an event 'ADDED' for the current ConfigMap (if it exists).
            timeout_seconds (int, optional): Duration of the watch in seconds. Defaults to 300.

        Yields:
            dict: Event with the keys 'type' ('ADDED', 'MODIFIED', 'DELETED', or 'BOOKMARK', which only carries a
                newer resource version) and 'object' (client.V1ConfigMap)

        Raises:
            client.exceptions.ApiException: If the watch fails, e.g. status 410 if the resource version is too old
                or status 403 if watching ConfigMaps is not allowed.
        """
        core_api = client.CoreV1Api(client.ApiClient())
        kwargs = {
            "field_selector": f"metadata.name={configmap_name}",
            "timeout_seconds": timeout_seconds,
            # Events 'BOOKMARK' keep the resource version of the watcher up to date while the ConfigMap does not change
            "allow_watch_bookmarks": True,
            # Client-side timeout (connect, read), so that a broken connection does not block forever
            "_request_timeout": (10, timeout_seconds + 30),
        }
        if resource_version:
            kwargs["resource_version"] = resource_version
        try:
            yield from watch.Watch().stream(core_api.list_namespaced_config_map, namespace, **kwargs)
        finally:
            core_api.api_client.close()
