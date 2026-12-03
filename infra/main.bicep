targetScope = 'resourceGroup'

param location string = resourceGroup().location
param prefix string = 'p2s-agent'
@description('Base64 DER public root certificate only, without PEM markers. Never supply a private key.')
param rootCertificateData string
param privateDnsZoneName string = 'apps.internal'
@description('Must not overlap the VNet, WSL2, local LAN or other connected networks.')
param vpnClientAddressPool string = '172.30.240.0/24'
@allowed([
  'VpnGw1AZ'
  'VpnGw2AZ'
])
param gatewaySku string = 'VpnGw1AZ'

var vnetPrefix = '10.70.0.0/16'
var gatewaySubnetId = '${vnet.id}/subnets/GatewaySubnet'
var resolverSubnetId = '${vnet.id}/subnets/dns-inbound'

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${prefix}-vnet'
  location: location
  properties: {
    addressSpace: {
      addressPrefixes: [
        vnetPrefix
      ]
    }
    subnets: [
      {
        name: 'workloads'
        properties: {
          addressPrefix: '10.70.1.0/24'
        }
      }
      {
        name: 'GatewaySubnet'
        properties: {
          addressPrefix: '10.70.255.0/27'
        }
      }
      {
        name: 'dns-inbound'
        properties: {
          addressPrefix: '10.70.2.0/28'
          delegations: [
            {
              name: 'dns-resolver'
              properties: {
                serviceName: 'Microsoft.Network/dnsResolvers'
              }
            }
          ]
        }
      }
    ]
  }
}

resource publicIp 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: '${prefix}-gateway-ip'
  location: location
  sku: {
    name: 'Standard'
  }
  properties: {
    publicIPAllocationMethod: 'Static'
  }
}

resource gateway 'Microsoft.Network/virtualNetworkGateways@2024-05-01' = {
  name: '${prefix}-gateway'
  location: location
  properties: {
    gatewayType: 'Vpn'
    vpnType: 'RouteBased'
    vpnGatewayGeneration: 'Generation1'
    activeActive: false
    enableBgp: false
    sku: {
      name: gatewaySku
      tier: gatewaySku
    }
    ipConfigurations: [
      {
        name: 'gateway-ip'
        properties: {
          privateIPAllocationMethod: 'Dynamic'
          publicIPAddress: {
            id: publicIp.id
          }
          subnet: {
            id: gatewaySubnetId
          }
        }
      }
    ]
    vpnClientConfiguration: {
      vpnClientAddressPool: {
        addressPrefixes: [
          vpnClientAddressPool
        ]
      }
      vpnClientProtocols: [
        'OpenVPN'
      ]
      vpnAuthenticationTypes: [
        'Certificate'
      ]
      vpnClientRootCertificates: [
        {
          name: 'p2s-agent-root'
          properties: {
            publicCertData: rootCertificateData
          }
        }
      ]
    }
  }
}

resource resolver 'Microsoft.Network/dnsResolvers@2022-07-01' = {
  name: '${prefix}-dns'
  location: location
  properties: {
    virtualNetwork: {
      id: vnet.id
    }
  }
}

resource inbound 'Microsoft.Network/dnsResolvers/inboundEndpoints@2022-07-01' = {
  parent: resolver
  name: 'inbound'
  location: location
  properties: {
    ipConfigurations: [
      {
        privateIpAllocationMethod: 'Dynamic'
        subnet: {
          id: resolverSubnetId
        }
      }
    ]
  }
}

resource zone 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: privateDnsZoneName
  location: 'global'
}

resource zoneLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = {
  parent: zone
  name: '${prefix}-link'
  location: 'global'
  properties: {
    registrationEnabled: false
    virtualNetwork: {
      id: vnet.id
    }
  }
}

output gatewayName string = gateway.name
output gatewayPublicIp string = publicIp.properties.ipAddress
output dnsInboundIp string = inbound.properties.ipConfigurations[0].privateIpAddress
output privateNetwork string = vnetPrefix
output workloadSubnetId string = '${vnet.id}/subnets/workloads'
output dnsZoneName string = zone.name
