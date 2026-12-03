# Azure deployment (not verified)

`main.bicep` describes a Container Apps API, a PostgreSQL Flexible Server 16 database, and a managed identity.
It is **not compiled, deployed or validated** in this build: Azure was not reachable from the verification
environment. Review it, run `az bicep build` and a what-if deployment before use.

Set `BROKER=postgres` (the default). The Azure Service Bus adapter implements the full broker port in code and is
tested against a fake client only (see `docs/ADR/0002-broker-adapter-azure-service-bus.md` for its deviations). This
template does not provision a Service Bus namespace.

Deploy example (after review):

```bash
az deployment group create -g <rg> -f deploy/azure/main.bicep \
  -p apiImage=<acr>/p24-api:1.0.0 postgresAdminPassword=<secret> authKeysJson="$AUTH_KEYS"
```

Keep the auth keys out of source control. Pass them from a secure store.
