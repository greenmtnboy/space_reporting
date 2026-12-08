terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source = "hashicorp/google"
      # Exact pre-incident pin matching committed .terraform.lock.hcl hashes
      # (see Dec 2026 HashiCorp release-key compromise advisory; do not upgrade until rotation is confirmed).
      version = "= 5.45.2"
    }
  }

  backend "gcs" {
    bucket = "trilogy-data-prod-terraform-state"
    prefix = "space-reporting/state"
  }
}

provider "google" {
  project               = var.project_id
  user_project_override = true
  billing_project       = var.project_id
}

resource "google_project_service" "apikeys" {
  project            = var.project_id
  service            = "apikeys.googleapis.com"
  disable_on_destroy = false
}

resource "google_project_service" "books" {
  project            = var.project_id
  service            = "books.googleapis.com"
  disable_on_destroy = false
}

resource "google_apikeys_key" "google_books" {
  project      = var.project_id
  name         = var.google_books_key_name
  display_name = "Space Reporting Google Books API Key"

  restrictions {
    api_targets {
      service = "books.googleapis.com"
    }
  }

  depends_on = [
    google_project_service.apikeys,
    google_project_service.books,
  ]
}
