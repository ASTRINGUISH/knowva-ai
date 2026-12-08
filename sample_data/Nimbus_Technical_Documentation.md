# Nimbus Platform — Technical Documentation

> FICTIONAL SAMPLE DATA for the KNOWVA AI demo. Orbitra Technologies is an invented company.

## Overview
Nimbus is Orbitra's multi-tenant analytics platform. It is composed of the Ingest service, the Query service and the
Portal web application. All services run on Kubernetes and store relational data in PostgreSQL 16.

## Authentication
Clients authenticate with the OAuth 2.0 client-credentials flow. Access tokens expire after 3600 seconds (one hour)
and must be refreshed by requesting a new token. API keys are scoped per tenant.

## Rate Limits
The public REST API allows 600 requests per minute per API key. Requests above the limit receive HTTP 429 with the
error code NIM-429 and a Retry-After header.

## Deployment
Nimbus uses blue-green deployments. A release is promoted only after automated smoke tests pass on the green
environment. Rollback is performed by switching traffic back to the blue environment.

## Reliability Targets
The platform targets 99.9% monthly availability. The recovery point objective (RPO) is 15 minutes and the
recovery time objective (RTO) is 4 hours. Database backups are taken every 15 minutes and retained for 35 days.

## Incident Management
Priority 1 (P1) incidents require an on-call engineer response within 15 minutes. P2 incidents require a response
within 1 hour. All P1 incidents need a written post-incident review within 5 working days.
