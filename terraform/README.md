# Space Reporting Terraform

Provisions GCP API keys and services used by `space_reporting` data enrichment pipelines
in `trilogy-data-prod`, storing state in `gs://trilogy-data-prod-terraform-state/space-reporting/state`.

## Resources
- Enables `apikeys.googleapis.com` and `books.googleapis.com` (`disable_on_destroy = false`)
- Creates `google_apikeys_key.google_books`, restricted strictly to `books.googleapis.com`

## Usage
```powershell
terraform init -lockfile=readonly
terraform plan
terraform apply

# Store the key directly into envx without printing plaintext:
terraform output -raw google_books_api_key | envx set GOOGLE_BOOKS_API_KEY --stdin
```

## Supply-Chain Pinning Note
`hashicorp/google` is strictly pinned to pre-incident version `= 5.45.2` with verified SHA-256 hashes in `.terraform.lock.hcl`. Always use `terraform init -lockfile=readonly` and do **not** run `terraform init -upgrade` or upgrade HashiCorp binaries/providers until HashiCorp confirms full release-key rotation and revocation (Dec 2026 advisory).
