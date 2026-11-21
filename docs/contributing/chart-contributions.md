# Chart Contributions

[Back to Artie Workbench Contributions](https://github.com/ArtieBots/ArtieWorkbench/blob/main/docs/contributing/artie-workbench-contributions.md) | [Forward to Simulator Contributions](https://github.com/ArtieBots/Artie/blob/main/docs/contributing/simulator-contributions.md)

This document provides guidelines and best practices for contributing
Helm Charts to the Artie project.

The requirements for the Helm Charts are in [Chart Requirements](../requirements/chart-requirements.md).

## Overview of Helm Charts

The Helm Charts are the way that any Docker image ever gets deployed to a physical Artie.

Once your Artie has the required Yocto images on its SBCs and bootloaders
on its MCUs, you should be able to update its software workload by means
of Helm Chart deployment.

The Helm Charts that we oficially provide for Arties currently
live in each component's `deploy/` directory (for example [ArDK's `deploy/`](https://github.com/ArtieBots/ArDK/tree/main/deploy)) (along
with an AI-written [HELM OVERVIEW](https://github.com/ArtieBots/ArDK/blob/main/deploy/HELM_ARCHITECTURE.md), which is probably good reading for this).

[Back to Artie Workbench Contributions](https://github.com/ArtieBots/ArtieWorkbench/blob/main/docs/contributing/artie-workbench-contributions.md) | [Forward to Simulator Contributions](https://github.com/ArtieBots/Artie/blob/main/docs/contributing/simulator-contributions.md)
