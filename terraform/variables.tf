variable "project_id" {
  description = "GCP project hosting the Google Books API service and restricted API key."
  type        = string
  default     = "trilogy-data-prod"
}

variable "google_books_key_name" {
  description = "Resource ID for the restricted Google Books API key."
  type        = string
  default     = "space-reporting-google-books"
}
