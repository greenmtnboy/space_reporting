output "google_books_api_key" {
  description = "Restricted Google Books API key string (sensitive)."
  value       = google_apikeys_key.google_books.key_string
  sensitive   = true
}

output "google_books_api_key_uid" {
  description = "Unique identifier of the Google Books API key resource."
  value       = google_apikeys_key.google_books.uid
}
