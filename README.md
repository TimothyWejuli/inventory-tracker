# Inventory Tracker

An event-driven inventory tracker deployed with Terraform on Azure. Sales are queued in Service Bus, a Python function updates stock in Azure SQL, secrets live in Key Vault, and an Azure OpenAI model is provisioned for restock recommendations that a Logic App is meant to email daily.

## The Business Problem This Lab Solves

Small retailers often track stock in a spreadsheet that someone updates after the fact. Counts drift, a busy sales day can overwrite edits, and nobody notices a product running low until the shelf is empty. Reordering is a guess based on memory.

This lab moves stock tracking into a pipeline: every sale becomes a message, a function applies it to a database, and low stock is flagged automatically. The OpenAI deployment and Logic App are the foundation for a daily restock recommendation email.

## How This Lab Solves It

| Business challenge | Solution in this lab | Where to find it |
|---|---|---|
| Sales are recorded by hand and counts drift | Each sale is a message on the `sale-events` Service Bus queue (lock duration 1 minute, max 3 deliveries) | `azurerm_servicebus_queue.sale_events` in `main.tf` |
| Stock must update reliably after every sale | Python function `func-inventory-<name>` is triggered by the queue, decrements `CurrentStock`, writes a `StockMovements` row and logs a warning when stock is at or below `MinimumStock` | `function_app/process_sale.py` |
| Inventory data needs a real database | Azure SQL server and `InventoryDB` (Basic), TLS 1.2 minimum | `azurerm_mssql_server`, `azurerm_mssql_database` |
| Passwords and keys end up in code | SQL connection string, Service Bus connection, OpenAI key and endpoint stored as Key Vault secrets; RBAC authorization; web app and function app get `Key Vault Secrets User` through managed identities | `azurerm_key_vault_secret.*`, `azurerm_role_assignment.*` |
| Reordering is guesswork | Azure OpenAI account with a `gpt-5-mini` deployment (`GlobalStandard`) for restock analysis | `azurerm_cognitive_deployment.gpt4o_mini` |
| Nobody sees the daily picture | Logic App `la-restock-daily-<name>` created as the shell for a daily email, and Log Analytics `law-inventory-<name>` (30-day retention) | `azurerm_logic_app_workflow`, `azurerm_log_analytics_workspace` |

**Status:** all resources below were created in `westus3` and showed `Succeeded` in `az resource list`. `InventoryDB` has been queried and holds five seeded products (see below). The Logic App workflow, the function code deployment and the OpenAI call have not been built or tested yet. See Follow-up Labs.

## Architecture

```mermaid
flowchart LR
    subgraph RG[rg-inventory-name]
        SB[sbns-inventory<br/>queue: sale-events]
        FN[func-inventory<br/>Python, Y1]
        SQL[(sql-inventory<br/>InventoryDB)]
        KV[kv-inventory<br/>RBAC secrets]
        WEB[app-inventory<br/>Linux web app, B1]
        AI[oai-inventory<br/>gpt-5-mini]
        LA[la-restock-daily<br/>Logic App shell]
        LAW[law-inventory<br/>Log Analytics]
    end
    Sale[Sale event] --> SB --> FN --> SQL
    FN -- low stock warning --> LAW
    FN -. secrets .-> KV
    WEB -. secrets .-> KV
    LA -. planned: read stock, ask model, email .-> AI
    LA -.-> SQL
```

## Files

| File | Purpose |
|---|---|
| `main.tf` | Provider, resource group, Key Vault, SQL, Service Bus, OpenAI, web app, function app, Logic App, Log Analytics |
| `variables.tf` | Name, region (default West US 3), SQL admin login and password (sensitive), alert email, tags |
| `outputs.tf` | Web app URL, function app name, SQL server FQDN, Service Bus namespace, Key Vault URI |
| `terraform.tfvars.example` | Template for the git-ignored `terraform.tfvars` |
| `function_app/` | `function.json` (Service Bus trigger), `process_sale.py`, `requirements.txt` |
| `screenshots/` | Evidence from the lab, referenced in this README |

## Deploy

```powershell
copy terraform.tfvars.example terraform.tfvars   # then edit the values
terraform init
terraform plan
terraform apply
```

Check what exists in Azure at any point:

```powershell
az resource list -g rg-inventory-timothy -o table
```

## Seed data and a low-stock check

After connecting to `InventoryDB`, a query returned five products with their current stock, minimum stock and supplier:

![Query results showing five seeded products](screenshots/01-sql-seed-data.png)

| Product | Current stock | Minimum stock | Supplier | Below minimum |
|---|---|---|---|---|
| Laptop | 15 | 5 | Primary Supplier Co | No |
| Wireless Mouse | 8 | 10 | Primary Supplier Co | Yes |
| USB-C Hub | 3 | 10 | Backup Supplier Inc | Yes |
| Monitor | 12 | 5 | Primary Supplier Co | No |
| Keyboard | 20 | 8 | Primary Supplier Co | No |

Two products, Wireless Mouse and USB-C Hub, are below their minimum. They are the rows a daily restock recommendation should pick up, and they give the function's low-stock warning something real to trigger on.

## Accessing the SQL database (add your IP first)

After deploying and signing in, I could not connect to `InventoryDB` until I added my own public IP address to the SQL server firewall. The only rule Terraform creates is `AllowAzureServices` (`0.0.0.0`), which lets Azure services in but not a laptop.

Portal: SQL server > **Networking** > **Add your client IPv4 address** > **Save**.

Or from PowerShell:

```powershell
$myIp = (Invoke-RestMethod https://api.ipify.org)
az sql server firewall-rule create `
  --resource-group rg-inventory-timothy `
  --server sql-inventory-timothy `
  --name AllowMyIp `
  --start-ip-address $myIp `
  --end-ip-address $myIp
```

Home IP addresses change, so repeat this if the connection starts failing later. A rule added outside Terraform is not in state, so `terraform destroy` removes it with the server, but delete it yourself if you keep the server.

## Troubleshooting

| Issue | Cause | Fix |
|---|---|---|
| `parsing the Subscription ID: the number of segments didn't match` | `azurerm_consumption_budget_subscription` needs the full ID, not a bare GUID | Used `data.azurerm_subscription.current.id` (or `"/subscriptions/${...subscription_id}"`) |
| `Missing newline after argument` | A GUID was pasted over an attribute name | Restored the reference |
| `ProvisioningDisabled` creating the SQL server | Subscription restricted for SQL in the first region | Deployed everything to `westus3` |
| App Service plan quota `Current Limit (B1 / Y1): 0` | No quota for B1 or Y1 in the first region | Same fix: `westus3` had quota |
| `ServiceModelDeprecated` for `gpt-4o-mini` `2024-07-18` | Model retired 03/31/2026 | Chose a model from the account's own list |
| `DeploymentModelNotSupported` | Used a label as the model name, then `gpt-5-mini` with version `2025-07-18` | Listed models with `az cognitiveservices account list-models`; `gpt-5-mini` is `2025-08-07` with `GlobalStandard` |
| `Provider produced inconsistent result` and `ResourceNotFound` (404) right after create | Resources created by an earlier failed apply were not visible or not in state | Checked `az resource list`, re-applied |
| `a resource with the ID ... already exists ... needs to be imported` | Failed applies left resources in Azure that were not in state | `terraform import` for the Log Analytics workspace and storage account, then `terraform apply` succeeded |
| Could not connect to SQL after login | Client IP not in the server firewall | Added my IP (see section above) |

Import commands used:

```powershell
$base = "/subscriptions/<sub-id>/resourceGroups/rg-inventory-timothy/providers"
terraform import azurerm_log_analytics_workspace.main "$base/Microsoft.OperationalInsights/workspaces/law-inventory-timothy"
terraform import azurerm_storage_account.functions "$base/Microsoft.Storage/storageAccounts/stfninventorytimothy"
```

Model deployment lesson: take the model name, version and SKU straight from the CLI listing. `gpt-5-mini` is a reasoning model, so app code should use `max_completion_tokens` and leave `temperature` at its default.

## Skills Demonstrated

- **Infrastructure as code:** Terraform with variables, sensitive values, outputs and the AzureRM 4.x provider
- **Event-driven design:** Service Bus queue feeding a Python Azure Function
- **Secrets management:** Key Vault with RBAC, managed identities and role assignments
- **Data:** Azure SQL provisioning and firewall access
- **AI services:** Azure OpenAI account and model deployment, including picking a supported model and SKU
- **Troubleshooting:** regional restrictions, quota limits, deprecated models, state drift and `terraform import`

## Security Notes

- `terraform.tfvars` and all state files are git-ignored. State contains the SQL password and the OpenAI key in plain text, so never commit it.
- The function app currently receives the Service Bus connection string as a plain app setting, and the SQL server name in `main.tf` is hardcoded rather than using `var.yourname`. Both are worth cleaning up (see below).

## Cleanup

To avoid ongoing charges (SQL, the B1 plan and Service Bus Standard all bill while they exist):

```powershell
terraform destroy
```

## Follow-up Labs

- Confirm the `StockMovements` table exists, since the function writes to it
- Deploy `function_app/` to the function app and send a test sale message that drops a product's stock
- Build the Logic App workflow: read low-stock rows, call the OpenAI deployment, email the result
- Replace connection strings with managed identity access for SQL and Service Bus
- Use `var.yourname` for the SQL server name
- Add a Log Analytics query showing low-stock warnings
