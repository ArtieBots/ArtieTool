# Chart Requirements

[Back to Chart Contributions](../contributing/chart-contributions.md) | [All requirements](https://github.com/ArtieBots/Artie/blob/main/docs/requirements/README.md)

Terms such as *Artie instance* are defined in the [glossary](https://github.com/ArtieBots/Artie/blob/main/docs/requirements/README.md#glossary).

## Software Components

ArDK comes with several software components that are expected to be part of every Helm deployment.
They are deployed by ArDK's base Helm Chart, [`artie-base`](https://github.com/ArtieBots/ArDK/tree/main/deploy/artie-base).

| ID | Name | Description | Milestone |
| :---: | :---: | ----- | :---: |
| SC1 | Metrics Collector | ArDK’s base Helm Chart must provide a service for collecting metrics and storing them in a way that Workbench can access, display, and delete them. | Aardvark |
| SC2 | Log Collector | ArDK’s base Helm Chart must provide a service for collecting logs and storing them in a way that Workbench can access, display, and delete them. | Aardvark |
| SC3 | RPC Service | ArDK’s base Helm Chart must provide a service for doing remote procedure calls, including discovery of available calls. | Aardvark |
| SC4 | Pub/Sub Service | ArDK’s base Helm Chart must provide a service for the publisher/subscriber paradigm of IPC, including discovery of topics. | Aardvark |
| SC5 | Artie API Service | ArDK’s base Helm Chart must provide a service that exposes a public API for mitigating traffic to/from the cluster. This service must autogenerate the API, including documentation, from the other services running in the cluster. | Aardvark |
| SC6 | Data Collector | ArDK’s base Helm Chart must provide a service that sniffs the CAN bus, logging all data to the log collector service as low-priority, possibly batched network transfers. | Aardvark |
