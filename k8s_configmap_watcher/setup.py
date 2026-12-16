# Copyright Institute for Automotive Engineering (ika), RWTH Aachen University
# SPDX-License-Identifier: Apache-2.0

import os
from glob import glob

from setuptools import find_packages, setup

package_name = "k8s_configmap_watcher"

setup(
    name=package_name,
    version="2.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        (os.path.join("share", package_name, "launch"), glob("launch/*launch.[pxy][yma]*")),
        (os.path.join("share", package_name, "config"), glob("config/*.json") + glob("config/*.yml")),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="Lukas Zanger",
    maintainer_email="lukas.zanger@rwth-aachen.de",
    description=(
        "ROS 2 node keeping the parameters of a target ROS 2 node in sync with a ROS 2 parameters file in a Kubernetes ConfigMap"
    ),
    license="Apache-2.0",
    tests_require=["pytest"],
    entry_points={
        "console_scripts": ["k8s_configmap_watcher = k8s_configmap_watcher.k8s_configmap_watcher:main"],
    },
)
