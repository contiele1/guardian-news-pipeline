## ROLE POLICY FOR THE LAMBDA

data "aws_iam_policy_document" "lambda_trust_policy" {
  statement {
    effect = "Allow"

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
    actions = ["sts:AssumeRole"]
  }
}

resource "aws_iam_role" "lambda_role" {
  name               = "lambda_role"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust_policy.json
}


## POLICY TO SEND TO QUEUE 

data "aws_iam_policy_document" "lambda_sqs_policy" {
  statement {
    resources = ["${aws_sqs_queue.terraform_queue.arn}"]
    actions   = ["sqs:GetQueueUrl", "sqs:SendMessage"]
  }
}

resource "aws_iam_policy" "lambda_sqs" {
  name   = "lambda-sqs"
  policy = data.aws_iam_policy_document.lambda_sqs_policy.json
}

resource "aws_iam_role_policy_attachment" "lambda_sqs_policy_attachment" {
  role       = aws_iam_role.lambda_role.name
  policy_arn = aws_iam_policy.lambda_sqs.arn
}


## POLICY TO WRITE CLOUDWATCH LOGS

resource "aws_iam_role_policy_attachment" "lambda_basic_execution" {
  role       = aws_iam_role.lambda_role.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}


## POLICY TO READ API KEY PARAMETER 

data "aws_region" "current" {}

data "aws_caller_identity" "current" {}

data "aws_iam_policy_document" "lambda_ssm_policy" {
  statement {
    resources = ["arn:aws:ssm:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:parameter${var.api_key_parameter_name}"]
    # Build the parameter's ARN instead of using an aws_ssm_parameter data source,
    # which would copy the decrypted key into the Terraform state.

    actions = ["ssm:GetParameter"]
  }
}

resource "aws_iam_policy" "lambda_ssm" {
  name   = "lambda-ssm"
  policy = data.aws_iam_policy_document.lambda_ssm_policy.json
}

resource "aws_iam_role_policy_attachment" "lambda_ssm_policy_attachment" {
  role       = aws_iam_role.lambda_role.name
  policy_arn = aws_iam_policy.lambda_ssm.arn
}
