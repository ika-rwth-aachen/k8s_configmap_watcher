# k8s_configmap_watcher

<p align="center">
  <a href="https://www.ros.org"><img src="https://img.shields.io/badge/ROS 2-jazzy-22314e"/></a>
  <a href="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/releases/latest"><img src="https://img.shields.io/github/v/release/ika-rwth-aachen/k8s_configmap_watcher"/></a>
  <a href="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/blob/main/LICENSE"><img src="https://img.shields.io/github/license/ika-rwth-aachen/k8s_configmap_watcher"/></a>
  <br>
  <a href="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/actions/workflows/docker-ros.yml"><img src="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/actions/workflows/docker-ros.yml/badge.svg"/></a>
  <a href="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/actions/workflows/compose-oci.yml"><img src="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/actions/workflows/compose-oci.yml/badge.svg"/></a>
  <a href="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/actions/workflows/helm-oci.yml"><img src="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/actions/workflows/helm-oci.yml/badge.svg"/></a>
  <a href="https://ika-rwth-aachen.github.io/k8s_configmap_watcher"><img src="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/actions/workflows/docs.yml/badge.svg"/></a>
  <a href="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/actions/workflows/consistency.yml"><img src="https://github.com/ika-rwth-aachen/k8s_configmap_watcher/actions/workflows/consistency.yml/badge.svg"/></a>
</p>

**ROS 2 node keeping the parameters of a target ROS 2 node in sync with a ROS 2 parameters file in a Kubernetes ConfigMap**

The *K8s ConfigMap Watcher* is a ROS 2 node which keeps the parameters of another ROS 2 node (target ROS node) in sync with a ROS 2 parameters file in a Kubernetes ConfigMap. It watches the ConfigMap with the Kubernetes watch API (or compares periodically if the watch does not work or is disabled), compares its parameters with the current parameters of the target ROS node and sets the differing parameters atomically. Hence, the parameters of a running ROS 2 node can be changed by editing the ConfigMap, without restarting the node.

For details on when and how the watcher compares, and on its structured log lines (`[EVAL]`) for evaluation, see [doc/IMPLEMENTATION.md](doc/IMPLEMENTATION.md).

<p align="center">
  <strong>🚀 <a href="#-quick-start">Quick Start</a></strong> • <strong>💻 <a href="#-development">Development</a></strong> • <strong>📝 <a href="#-documentation">Documentation</a></strong>
</p>

> [!IMPORTANT]  
> This repository is open-sourced and maintained by the [**Institute for Automotive Engineering (ika) at RWTH Aachen University**](https://www.ika.rwth-aachen.de/).  
> **Advanced C-ITS Use Cases** are one of many research topics within our [*Vehicle Intelligence & Automated Driving*](https://www.ika.rwth-aachen.de/en/competences/fields-of-research/vehicle-intelligence-automated-driving.html) domain.  
> If you would like to learn more about how we can support your advanced driver assistance and automated driving efforts, feel free to reach out to us!  
> :email: ***opensource@ika.rwth-aachen.de***

## 🚀 Quick Start

The [demo](demo/demo.yml) runs the watcher in a local Kubernetes cluster together with the [OpenADS demo service](https://github.com/openads-project/openads_demo_service) as target ROS node, whose parameter `param` is kept in sync with a ConfigMap. It requires [Docker](https://docs.docker.com/engine/install/), [k3d](https://k3d.io), [kubectl](https://kubernetes.io/docs/tasks/tools/) and an amd64 machine (image of the demo service).

1. Create a local Kubernetes cluster (k3d also switches kubectl to it) and deploy the demo from the repository root. The first start pulls the container images.
    ```bash
    k3d cluster create k8s-configmap-watcher-demo
    kubectl apply -f demo/demo.yml
    kubectl wait --for=condition=Available deployment --all --timeout=10m
    ```
1. Follow the log lines of the demo service about `param`.
    ```bash
    kubectl logs -f deployment/openads-demo-service | grep --line-buffered "parameter 'param'"
    ```
1. In a second terminal, change `param` in the ConfigMap, e.g., to `2.0`, and observe how the demo service logs `Reconfigured parameter 'param' to: 2.000000` without a restart.
    ```bash
    kubectl edit configmap openads-demo-service-params
    ```
1. Delete the cluster.
    ```bash
    k3d cluster delete k8s-configmap-watcher-demo
    ```

To keep the parameters of another ROS 2 node in sync, adapt the ConfigMap and the parameters of the watcher (see [package README](k8s_configmap_watcher/README.md#parameters)) in the demo.

## 💻 Development

### Set up Development Environment

1. Clone the repository.
    ```bash
    git clone https://github.com/ika-rwth-aachen/k8s_configmap_watcher.git
    ```
1. Initialize the [`.openads-dev-environment`](https://github.com/openads-project/openads-dev-environment) submodule containing development environment configuration.
    ```bash
    cd k8s_configmap_watcher
    git submodule update --init --recursive
    ```
1. Open the repository in [Visual Studio Code](https://code.visualstudio.com).
    ```bash
    code .
    ```
1. Install the recommended VS Code extensions.
    > *Ctrl+Shift+P / Extensions: Show Recommended Extensions / Install Workspace Recommended Extensions (Cloud Download Icon)*
1. Reopen the repository in a [Dev Container](https://code.visualstudio.com/docs/devcontainers/containers).
    > *Ctrl+Shift+P / Dev Containers: Rebuild and Reopen in Container*

### Build

> *Ctrl+Shift+B*

```bash
colcon build
```

### Run Tests

> *Ctrl+Shift+P / Tasks: Run Test Task*

```bash
colcon build --cmake-args -DCMAKE_EXPORT_COMPILE_COMMANDS=1
colcon test
colcon test-result --verbose
```


## 📝 Documentation

Package and node interfaces are documented in the respective package READMEs listed below. Implementation details are found in the [Source Code Documentation](https://ika-rwth-aachen.github.io/k8s_configmap_watcher).

| Package | Description |
| --- | --- |
| [k8s_configmap_watcher](k8s_configmap_watcher/README.md) | ROS 2 node keeping the parameters of a target ROS 2 node in sync with a ROS 2 parameters file in a Kubernetes ConfigMap |

## ⚖️ Licensing

The source code in this repository is licensed under Apache-2.0, see [LICENSE](LICENSE). Container images provided by this repository may contain third-party software shipped with their own license terms.

## 🙏 Acknowledgements

Development and maintenance of this repository are supported by the following projects. We acknowledge the funding of the respective institutions.

| Project | Funding Institution | Grant Number |
| --- | --- | --- |
| [autotech.agil](https://www.autotechagil.de/) | 🇩🇪 Federal Ministry for Research, Technology and Space (BMFTR) | 01IS22088A |
| [iEXODDUS](https://iexoddus-project.eu/) | 🇪🇺 European Union | 101146091 |

<p>
  <img src="https://www.drought.uni-freiburg.de/stressres/images/bmftr-logo/image" height=70>
  <img src="https://ec.europa.eu/regional_policy/images/information-sources/logo-download-center/eu_funded_en.jpg" height=70>
</p>

<sub><sup>Funded by the European Union. Views and opinions expressed are however those of the author(s) only and do not necessarily reflect those of the European Union or the European Climate, Infrastructure and Environment Executive Agency (CINEA). Neither the European Union nor CINEA can be held responsible for them.</sup></sub>
