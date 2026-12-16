#!/usr/bin/env bash
# Remove everything deploy.sh created, so nothing keeps billing.
#   bash deploy/aws-lambda/teardown.sh            (asks before deleting)
#   bash deploy/aws-lambda/teardown.sh --yes      (no prompt)
# Uses the same AWS_REGION and APP_NAME settings as deploy.sh.
set -uo pipefail

REGION="${AWS_REGION:-us-east-2}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION" AWS_PAGER=""
APP="${APP_NAME:-image-enhancer}"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)" || exit 1
FUNCTION="$APP-api"; ECR_REPO="$APP-api"; LAMBDA_ROLE="$APP-lambda-role"
BUILD_PROJECT="$APP-image-build"; BUILD_ROLE="$APP-codebuild-role"
BUCKET="$APP-frontend-$ACCOUNT-$REGION"; OAC_NAME="$APP-oac"

echo "This deletes the $APP app in account $ACCOUNT, region $REGION:"
echo "  Lambda $FUNCTION and its URL, ECR repo $ECR_REPO (all images), S3 bucket $BUCKET (all files),"
echo "  the CloudFront distribution, CodeBuild project $BUILD_PROJECT, IAM roles, log groups and the budget."
if [ "${1:-}" != "--yes" ]; then
  read -r -p "Type delete to continue: " answer
  [ "$answer" = "delete" ] || { echo "Nothing deleted."; exit 0; }
fi

step() { printf '\n==> %s\n' "$*"; }

step "Lambda function and URL"
aws lambda delete-function-url-config --function-name "$FUNCTION" 2>/dev/null
aws lambda delete-function --function-name "$FUNCTION" 2>/dev/null && echo "deleted $FUNCTION"

step "ECR repository"
aws ecr delete-repository --repository-name "$ECR_REPO" --force >/dev/null 2>&1 && echo "deleted $ECR_REPO"

step "CodeBuild project"
aws codebuild delete-project --name "$BUILD_PROJECT" 2>/dev/null && echo "deleted $BUILD_PROJECT"

step "S3 bucket"
aws s3 rb "s3://$BUCKET" --force 2>/dev/null && echo "deleted $BUCKET"

step "CloudFront distribution (disabling first; this waits up to ~15 minutes)"
DIST_ID="$(aws cloudfront list-distributions \
  --query "DistributionList.Items[?Comment=='$APP frontend'].Id | [0]" --output text 2>/dev/null)"
if [ -n "$DIST_ID" ] && [ "$DIST_ID" != "None" ]; then
  ETAG="$(aws cloudfront get-distribution-config --id "$DIST_ID" --query ETag --output text)"
  aws cloudfront get-distribution-config --id "$DIST_ID" --query DistributionConfig --output json \
    | python3 -c 'import json,sys; c=json.load(sys.stdin); c["Enabled"]=False; print(json.dumps(c))' > /tmp/dist-off.json
  if aws cloudfront update-distribution --id "$DIST_ID" --if-match "$ETAG" \
       --distribution-config file:///tmp/dist-off.json >/dev/null; then
    aws cloudfront wait distribution-deployed --id "$DIST_ID"
    ETAG="$(aws cloudfront get-distribution-config --id "$DIST_ID" --query ETag --output text)"
    aws cloudfront delete-distribution --id "$DIST_ID" --if-match "$ETAG" && echo "deleted $DIST_ID"
  fi
fi
OAC_ID="$(aws cloudfront list-origin-access-controls \
  --query "OriginAccessControlList.Items[?Name=='$OAC_NAME'].Id | [0]" --output text 2>/dev/null)"
if [ -n "$OAC_ID" ] && [ "$OAC_ID" != "None" ]; then
  ETAG="$(aws cloudfront get-origin-access-control --id "$OAC_ID" --query ETag --output text)"
  aws cloudfront delete-origin-access-control --id "$OAC_ID" --if-match "$ETAG" && echo "deleted OAC $OAC_ID"
fi

step "IAM roles"
aws iam detach-role-policy --role-name "$LAMBDA_ROLE" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole 2>/dev/null
aws iam delete-role --role-name "$LAMBDA_ROLE" 2>/dev/null && echo "deleted $LAMBDA_ROLE"
aws iam delete-role-policy --role-name "$BUILD_ROLE" --policy-name build 2>/dev/null
aws iam delete-role --role-name "$BUILD_ROLE" 2>/dev/null && echo "deleted $BUILD_ROLE"

step "Log groups"
for lg in "/aws/lambda/$FUNCTION" "/aws/codebuild/$BUILD_PROJECT"; do
  aws logs delete-log-group --log-group-name "$lg" 2>/dev/null && echo "deleted $lg"
done

step "Budget"
aws budgets delete-budget --account-id "$ACCOUNT" --budget-name "$APP-monthly" 2>/dev/null && echo "deleted $APP-monthly"

echo
echo "Teardown finished. Anything not listed above was already gone."
