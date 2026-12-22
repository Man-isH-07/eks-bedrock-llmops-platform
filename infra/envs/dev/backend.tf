terraform {
  backend "s3" {
    bucket         = "eks-bedrock-llmops-shared-tfstate-821645410642-ap-south-1"
    key            = "envs/dev/terraform.tfstate"
    region         = "ap-south-1"
    dynamodb_table = "eks-bedrock-llmops-shared-tflock"
    encrypt        = true
  }
}