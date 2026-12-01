variable "sqs_name" {
  type    = string
  default = "guardian_content"
}

variable "lambda_name" {
  type    = string
  default = "call_and_send"
}

variable "api_key_parameter_name" {
  description = "Name of the SSM SecureString parameter holding the Guardian API key. Created by hand (see README), not by Terraform, so the key never enters state."
  type        = string
  default     = "/guardian/api_key"
}