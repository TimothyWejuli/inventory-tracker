# AI Inventory Tracker with Azure Functions

An event-driven inventory tracker deployed with Terraform on Azure. Sales are queued in Service Bus, a Python function updates stock in Azure SQL, secrets live in Key Vault, and every morning a Logic App sends current stock to an Azure OpenAI model and emails the restock recommendation.

**Video walkthrough:** [AI Inventory Tracker with Azure Functions (Loom)](https://www.loom.com/share/c0df3e09f24e49dcbf747e2fd1a233bf)

## The Business Problem This Lab Solves

Small retailers often track stock in a spreadsheet that someone updates after the fact. Counts drift, a busy sales day can overwrite edits, and nobody notices a product running low until the shelf is empty. Reordering is a guess based on memory.

This lab moves stock tracking into a pipeline: every sale becomes a message, a function applies it to a database, and low stock is flagged automatically. Every morning at 6:00 AM a Logic App reads stock levels, asks an Azure OpenAI model which products to reorder, and emails the answer.

## How This Lab Solves It

| Business challenge | Solution in this lab | Where to find it |
|---|---|---|
| Sales are recorded by hand and counts drift | Each sale is a message on the `sale-events` Service Bus queue (lock duration 1 minute, max 3 deliveries) | `azurerm_servicebus_queue.sale_events` in `main.tf` |
| Stock must update reliably after every sale | Python function `func-inventory-<name>` is triggered by the queue, decrements `CurrentStock`, writes a `StockMovements` row and logs a warning when stock is at or below `MinimumStock` | `function_app/process_sale.py` |
| Inventory data needs a real database | Azure SQL server and `InventoryDB` (Basic), TLS 1.2 minimum | `azurerm_mssql_server`, `azurerm_mssql_database` |
| Passwords and keys end up in code | SQL connection string, Service Bus connection, OpenAI key and endpoint stored as Key Vault secrets; RBAC authorization; web app and function app get `Key Vault Secrets User` through managed identities | `azurerm_key_vault_secret.*`, `azurerm_role_assignment.*` |
| Reordering is guesswork | Azure OpenAI account with a `gpt-5-mini` deployment (`GlobalStandard`) that turns stock, minimums, lead times and 30-day sales into a reorder plan | `azurerm_cognitive_deployment.gpt4o_mini` |
| Nobody sees the daily picture | Logic App `la-restock-daily-<name>` runs at 6:00 AM: SQL query → Azure OpenAI → Outlook email. Log Analytics `law-inventory-<name>` (30-day retention) | `azurerm_logic_app_workflow` (resource), workflow built in the Azure portal designer |

**Status:** all resources were created in `westus3` and showed `Succeeded` in `az resource list`. `InventoryDB` holds five seeded products (see below). The daily Logic App workflow ran successfully end to end and delivered the restock email shown below. The sale-processing function code is written, but deploying it and testing a sale end to end is still a follow-up.

## Architecture

![Architecture: Terraform deploys the resource group; sale flow through Service Bus, Function and SQL; daily Logic App to Azure OpenAI to Outlook email](screenshots/00-architecture.png)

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

## Daily restock email (Logic App)

Terraform creates the Logic App resource. The workflow steps were built in the Azure portal Logic App designer:

| Step | Action | Key settings |
|---|---|---|
| 1 | Recurrence | Daily at 6:00 AM |
| 2 | SQL Server: Execute a query (V2) | Joins `Products`, `Suppliers` and `StockMovements` for stock, minimum, unit cost, supplier, lead time and units sold in the last 30 days, lowest stock first |
| 3 | HTTP (POST) | `https://<openai-account>.openai.azure.com/openai/deployments/gpt-5-mini/chat/completions`, query `api-version=2025-04-01-preview`, `api-key` header, body with a system prompt and the SQL rows, `max_completion_tokens` |
| 4 | Office 365 Outlook: Send an email (V2) | Body: `body('HTTP')?['choices']?[0]?['message']?['content']` |

Result from a successful run: the model flagged USB-C Hub (order 7 units, current 3 vs minimum 10, 7-day lead time) and Wireless Mouse (order 2 units, current 8 vs minimum 10), and recommended no reorder for Monitor, Laptop and Keyboard.

The email noted that 30-day sales were unknown. `UnitsSoldLast30Days` came back NULL because no `SALE` movements exist yet, which is expected until the sale function is deployed and processing messages.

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
| Restock email arrived blank even though every Logic App step succeeded | `gpt-5-mini` is a reasoning model and spends part of the token limit on hidden reasoning; the limit was too low, so `content` came back empty | Raised `max_completion_tokens` so the model has room left for the answer |
| HTTP step `Unauthorized` (401) | `api-key` header was empty | Added the key from the OpenAI resource |
| HTTP step `NotFound` (404) | URI still held a `<deployment-name>` placeholder | Got the real name with `terraform state show azurerm_cognitive_deployment.gpt4o_mini` and used `/openai/deployments/gpt-5-mini/chat/completions` |
| PowerShell `The '<' operator is reserved for future use` | A `<your-rg>` placeholder was pasted literally | Replaced placeholders with real values, or read them from Terraform state |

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
- **AI services:** Azure OpenAI account and model deployment, including picking a supported model and SKU, and calling the chat completions API
- **Workflow automation:** Logic Apps recurrence, SQL connector, HTTP action, Office 365 Outlook connector and workflow expressions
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
- Deploy `function_app/` to the function app and send a test sale message with `send_test.py` that drops a product's stock
- Define the Logic App workflow in code (Terraform or an ARM template) instead of only the portal designer
- Store the OpenAI key for the Logic App in Key Vault instead of the HTTP header
- Format the email as HTML with line breaks and use `ISNULL(SUM(...), 0)` so products with no sales show 0
- Replace connection strings with managed identity access for SQL and Service Bus
- Use `var.yourname` for the SQL server name
- Add a Log Analytics query showing low-stock warnings
