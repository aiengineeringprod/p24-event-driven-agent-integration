// P24 event-driven agent integration: Container Apps (API) and PostgreSQL Flexible Server 16.
// The broker defaults to PostgreSQL. Azure Service Bus is a documented adapter (docs/ADR/0002), not provisioned here.
// NOT compiled, deployed or validated in this verification: Azure was not reachable. Review before use.
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param prefix string = 'p24-integration'
param apiImage string
@secure()
param postgresAdminPassword string
@secure()
param authKeysJson string

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${prefix}-identity'
  location: location
}

resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: '${prefix}-pg'
  location: location
  sku: { name: 'Standard_B1ms', tier: 'Burstable' }
  properties: {
    version: '16'
    administratorLogin: 'p24admin'
    administratorLoginPassword: postgresAdminPassword
    storage: { storageSizeGB: 32 }
    backup: { backupRetentionDays: 7, geoRedundantBackup: 'Disabled' }
    highAvailability: { mode: 'Disabled' }
  }
}

resource database 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2024-08-01' = {
  parent: postgres
  name: 'p24'
  properties: { charset: 'UTF8', collation: 'en_US.utf8' }
}

resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${prefix}-env'
  location: location
  properties: {}
}

resource api 'Microsoft.App/containerApps@2024-03-01' = {
  name: '${prefix}-api'
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    managedEnvironmentId: environment.id
    configuration: {
      ingress: { external: false, targetPort: 8000 }
      secrets: [
        {
          name: 'database-url'
          value: 'postgresql+asyncpg://p24admin:${postgresAdminPassword}@${postgres.properties.fullyQualifiedDomainName}:5432/p24?ssl=require'
        }
        { name: 'auth-keys', value: authKeysJson }
      ]
    }
    template: {
      containers: [
        {
          name: 'api'
          image: apiImage
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: [
            { name: 'DATABASE_URL', secretRef: 'database-url' }
            { name: 'AUTH_KEYS', secretRef: 'auth-keys' }
            { name: 'BROKER', value: 'postgres' }
            { name: 'FAULTS_ENABLED', value: 'false' }
          ]
        }
      ]
      scale: { minReplicas: 1, maxReplicas: 2 }
    }
  }
}

output apiName string = api.name
