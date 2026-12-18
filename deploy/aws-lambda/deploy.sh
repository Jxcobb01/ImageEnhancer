#!/usr/bin/env bash
# Deploy the AI Image Enhancer to AWS: backend on Lambda (container image +
# function URL with response streaming), frontend on S3 + CloudFront.
#
# Run it in AWS CloudShell (or anywhere with AWS CLI v2, git, Node 18+ and
# credentials for the target account):
#   git clone --depth 1 -b <branch> https://github.com/Jxcobb01/ImageEnhancer.git /tmp/ImageEnhancer
#   bash /tmp/ImageEnhancer/deploy/aws-lambda/deploy.sh
#
# Safe to re-run: existing resources are reused and updated.
# Settings (environment variables, all optional):
#   AWS_REGION      region to deploy in (default us-east-2)
#   APP_NAME        name prefix for every resource (default image-enhancer)
#   GIT_REF         branch or tag CodeBuild builds (default: the checked-out branch)
#   BUILD_MODE      codebuild (default) or local (docker build in this shell)
#   BUDGET_EMAIL    if set, creates a $BUDGET_USD monthly cost budget that emails here
#   BUDGET_USD      budget amount in USD (default 10)
#   MEMORY_MB       Lambda memory, which also sets CPU (default 3008)
#   MAX_CONCURRENCY reserved concurrency cap (default 2; skipped if the account can't reserve)
set -euo pipefail

REGION="${AWS_REGION:-us-east-2}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION" AWS_PAGER=""
APP="${APP_NAME:-image-enhancer}"
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
GIT_URL="${GIT_URL:-https://github.com/Jxcobb01/ImageEnhancer.git}"
GIT_REF="${GIT_REF:-$(git -C "$REPO_DIR" rev-parse --abbrev-ref HEAD)}"
BUILD_MODE="${BUILD_MODE:-codebuild}"
BUDGET_USD="${BUDGET_USD:-10}"
MEMORY_MB="${MEMORY_MB:-3008}"
MAX_CONCURRENCY="${MAX_CONCURRENCY:-2}"
MAX_UPLOAD_MB=4   # Lambda caps request bodies at 6 MB, and binary bodies arrive base64-encoded.

ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
ECR_REPO="$APP-api"
ECR_URI="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com/$ECR_REPO"
FUNCTION="$APP-api"
LAMBDA_ROLE="$APP-lambda-role"
BUILD_PROJECT="$APP-image-build"
BUILD_ROLE="$APP-codebuild-role"
BUCKET="$APP-frontend-$ACCOUNT-$REGION"
OAC_NAME="$APP-oac"
TAGS="Key=app,Value=$APP"
OUT_FILE="$REPO_DIR/deploy/aws-lambda/outputs.env"

# Lambda needs a plain single-platform image manifest, so turn off buildx
# provenance attestations when buildx is in use.
PROVENANCE_FLAG=""
docker buildx version >/dev/null 2>&1 && PROVENANCE_FLAG="--provenance=false"

log() { printf '\n==> %s\n' "$*"; }
exists() { "$@" >/dev/null 2>&1; }

log "Account $ACCOUNT, region $REGION, building $GIT_URL @ $GIT_REF"

# ---------------------------------------------------------------- ECR
log "ECR repository $ECR_REPO"
if ! exists aws ecr describe-repositories --repository-names "$ECR_REPO"; then
  aws ecr create-repository --repository-name "$ECR_REPO" \
    --image-scanning-configuration scanOnPush=true --tags Key=app,Value="$APP" >/dev/null
fi
aws ecr put-lifecycle-policy --repository-name "$ECR_REPO" --lifecycle-policy-text '{
  "rules": [{"rulePriority": 1, "description": "Keep the 3 newest images",
             "selection": {"tagStatus": "any", "countType": "imageCountMoreThan", "countNumber": 3},
             "action": {"type": "expire"}}]}' >/dev/null

IMAGE_TAG="$(date -u +%Y%m%d%H%M%S)"

build_local() {
  log "Building the image here with Docker"
  aws ecr get-login-password | docker login --username AWS --password-stdin "$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
  docker build --platform linux/amd64 $PROVENANCE_FLAG -t "$ECR_URI:$IMAGE_TAG" "$REPO_DIR/backend"
  docker push "$ECR_URI:$IMAGE_TAG"
}

build_codebuild() {
  log "Building the image with CodeBuild ($BUILD_PROJECT)"
  if ! exists aws iam get-role --role-name "$BUILD_ROLE"; then
    aws iam create-role --role-name "$BUILD_ROLE" --tags $TAGS --assume-role-policy-document '{
      "Version": "2012-10-17",
      "Statement": [{"Effect": "Allow", "Principal": {"Service": "codebuild.amazonaws.com"}, "Action": "sts:AssumeRole"}]}' >/dev/null
  fi
  aws iam put-role-policy --role-name "$BUILD_ROLE" --policy-name build --policy-document "{
    \"Version\": \"2012-10-17\",
    \"Statement\": [
      {\"Effect\": \"Allow\", \"Action\": \"ecr:GetAuthorizationToken\", \"Resource\": \"*\"},
      {\"Effect\": \"Allow\", \"Action\": [\"ecr:BatchCheckLayerAvailability\", \"ecr:InitiateLayerUpload\", \"ecr:UploadLayerPart\",
        \"ecr:CompleteLayerUpload\", \"ecr:PutImage\", \"ecr:BatchGetImage\", \"ecr:GetDownloadUrlForLayer\"],
       \"Resource\": \"arn:aws:ecr:$REGION:$ACCOUNT:repository/$ECR_REPO\"},
      {\"Effect\": \"Allow\", \"Action\": [\"logs:CreateLogGroup\", \"logs:CreateLogStream\", \"logs:PutLogEvents\"],
       \"Resource\": \"arn:aws:logs:$REGION:$ACCOUNT:log-group:/aws/codebuild/$BUILD_PROJECT*\"}]}"
  local buildspec
  buildspec="$(cat <<'SPEC'
version: 0.2
phases:
  pre_build:
    commands:
      - git clone --depth 1 -b "$GIT_REF" "$GIT_URL" src
      - aws ecr get-login-password | docker login --username AWS --password-stdin "${ECR_URI%%/*}"
  build:
    commands:
      - if docker buildx version >/dev/null 2>&1; then P=--provenance=false; else P=; fi; docker build --platform linux/amd64 $P -t "$ECR_URI:$IMAGE_TAG" src/backend
      - docker push "$ECR_URI:$IMAGE_TAG"
      - docker image inspect -f 'Image size {{.Size}} bytes' "$ECR_URI:$IMAGE_TAG"
SPEC
)"
  local source env
  source="$(python3 -c 'import json,sys; print(json.dumps({"type":"NO_SOURCE","buildspec":sys.argv[1]}))' "$buildspec")"
  env='{"type":"LINUX_CONTAINER","image":"aws/codebuild/standard:7.0","computeType":"BUILD_GENERAL1_SMALL","privilegedMode":true}'
  local role_arn="arn:aws:iam::$ACCOUNT:role/$BUILD_ROLE"
  if [ "$(aws codebuild batch-get-projects --names "$BUILD_PROJECT" --query 'length(projects)' --output text)" = "1" ]; then
    aws codebuild update-project --name "$BUILD_PROJECT" --source "$source" --environment "$env" \
      --service-role "$role_arn" >/dev/null
  else
    # A new role can take a few seconds before CodeBuild may assume it.
    for _ in 1 2 3 4 5 6; do
      if aws codebuild create-project --name "$BUILD_PROJECT" --source "$source" --artifacts type=NO_ARTIFACTS \
           --environment "$env" --service-role "$role_arn" --timeout-in-minutes 30 \
           --tags key=app,value="$APP" >/dev/null 2>/tmp/cb-err; then break; fi
      grep -q "not authorized to perform sts:AssumeRole\|InvalidInputException" /tmp/cb-err || { cat /tmp/cb-err; return 1; }
      sleep 10
    done
    [ "$(aws codebuild batch-get-projects --names "$BUILD_PROJECT" --query 'length(projects)' --output text)" = "1" ] \
      || { cat /tmp/cb-err; return 1; }
  fi
  local build_id
  build_id="$(aws codebuild start-build --project-name "$BUILD_PROJECT" --environment-variables-override \
    name=GIT_URL,value="$GIT_URL" name=GIT_REF,value="$GIT_REF" name=ECR_URI,value="$ECR_URI" \
    name=IMAGE_TAG,value="$IMAGE_TAG" --query build.id --output text)" || return 1
  echo "Build $build_id started (about 5-10 minutes)"
  local status="IN_PROGRESS"
  while [ "$status" = "IN_PROGRESS" ]; do
    sleep 20
    status="$(aws codebuild batch-get-builds --ids "$build_id" --query 'builds[0].buildStatus' --output text)"
    printf '.'
  done
  echo " $status"
  [ "$status" = "SUCCEEDED" ]
}

if [ "$BUILD_MODE" = "local" ]; then
  build_local
elif ! build_codebuild; then
  echo "CodeBuild failed or is not available in this account; falling back to a local Docker build."
  build_local
fi
IMAGE_DIGEST="$(aws ecr describe-images --repository-name "$ECR_REPO" --image-ids imageTag="$IMAGE_TAG" \
  --query 'imageDetails[0].imageDigest' --output text)"
IMAGE_URI="$ECR_URI@$IMAGE_DIGEST"
log "Image $IMAGE_URI"

# ---------------------------------------------------------------- Lambda
log "Lambda execution role $LAMBDA_ROLE"
if ! exists aws iam get-role --role-name "$LAMBDA_ROLE"; then
  aws iam create-role --role-name "$LAMBDA_ROLE" --tags $TAGS --assume-role-policy-document '{
    "Version": "2012-10-17",
    "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name "$LAMBDA_ROLE" \
    --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
  sleep 10  # let the new role propagate before Lambda uses it
fi
LAMBDA_ROLE_ARN="arn:aws:iam::$ACCOUNT:role/$LAMBDA_ROLE"

lambda_env() {
  # $1 = CORS origins
  python3 -c 'import json,sys; print(json.dumps({"Variables": {
    "CORS_ORIGINS": sys.argv[1], "MAX_UPLOAD_MB": sys.argv[2], "MODEL_NAME": "realesr-general-x4v3",
    "AWS_LWA_PORT": "8080", "AWS_LWA_READINESS_CHECK_PATH": "/health", "AWS_LWA_INVOKE_MODE": "response_stream",
    "AWS_LWA_ASYNC_INIT": "true", "HOME": "/tmp"}}))' "$1" "$MAX_UPLOAD_MB"
}

log "Lambda function $FUNCTION"
if exists aws lambda get-function --function-name "$FUNCTION"; then
  aws lambda update-function-code --function-name "$FUNCTION" --image-uri "$IMAGE_URI" >/dev/null
  aws lambda wait function-updated-v2 --function-name "$FUNCTION"
else
  for _ in 1 2 3 4 5 6; do
    if aws lambda create-function --function-name "$FUNCTION" --package-type Image --code ImageUri="$IMAGE_URI" \
         --role "$LAMBDA_ROLE_ARN" --architectures x86_64 --memory-size "$MEMORY_MB" --timeout 180 \
         --environment "$(lambda_env "http://localhost:3000")" --tags app="$APP" >/dev/null 2>/tmp/lambda-err; then break; fi
    grep -q "cannot be assumed\|InvalidParameterValueException" /tmp/lambda-err || { cat /tmp/lambda-err; exit 1; }
    sleep 10
  done
  exists aws lambda get-function --function-name "$FUNCTION" || { cat /tmp/lambda-err; exit 1; }
  aws lambda wait function-active-v2 --function-name "$FUNCTION"
fi

log "Concurrency cap ($MAX_CONCURRENCY)"
if ! aws lambda put-function-concurrency --function-name "$FUNCTION" \
       --reserved-concurrent-executions "$MAX_CONCURRENCY" >/dev/null 2>/tmp/conc-err; then
  echo "Could not reserve concurrency (common on new accounts, whose whole-account limit is already low):"
  cat /tmp/conc-err
fi

log "Function URL (public, response streaming)"
if ! exists aws lambda get-function-url-config --function-name "$FUNCTION"; then
  aws lambda create-function-url-config --function-name "$FUNCTION" --auth-type NONE \
    --invoke-mode RESPONSE_STREAM >/dev/null
else
  aws lambda update-function-url-config --function-name "$FUNCTION" --auth-type NONE \
    --invoke-mode RESPONSE_STREAM >/dev/null
fi
aws lambda add-permission --function-name "$FUNCTION" --statement-id PublicUrlInvokeUrl \
  --action lambda:InvokeFunctionUrl --principal '*' --function-url-auth-type NONE >/dev/null 2>&1 || true
aws lambda add-permission --function-name "$FUNCTION" --statement-id PublicUrlInvokeFunction \
  --action lambda:InvokeFunction --principal '*' --invoked-via-function-url >/dev/null 2>/tmp/perm-err \
  || grep -q ResourceConflictException /tmp/perm-err \
  || { echo "Warning: could not add the lambda:InvokeFunction permission (update the AWS CLI?):"; cat /tmp/perm-err; }
API_URL="$(aws lambda get-function-url-config --function-name "$FUNCTION" --query FunctionUrl --output text)"
API_URL="${API_URL%/}"
log "API URL $API_URL"

# ---------------------------------------------------------------- Frontend: S3 + CloudFront
log "S3 bucket $BUCKET (private)"
if ! exists aws s3api head-bucket --bucket "$BUCKET"; then
  if [ "$REGION" = "us-east-1" ]; then
    aws s3api create-bucket --bucket "$BUCKET" >/dev/null
  else
    aws s3api create-bucket --bucket "$BUCKET" --create-bucket-configuration LocationConstraint="$REGION" >/dev/null
  fi
fi
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-tagging --bucket "$BUCKET" --tagging "TagSet=[{Key=app,Value=$APP}]"

log "CloudFront origin access control"
OAC_ID="$(aws cloudfront list-origin-access-controls \
  --query "OriginAccessControlList.Items[?Name=='$OAC_NAME'].Id | [0]" --output text)"
if [ -z "$OAC_ID" ] || [ "$OAC_ID" = "None" ]; then
  OAC_ID="$(aws cloudfront create-origin-access-control --origin-access-control-config \
    "Name=$OAC_NAME,SigningProtocol=sigv4,SigningBehavior=always,OriginAccessControlOriginType=s3" \
    --query OriginAccessControl.Id --output text)"
fi

log "CloudFront distribution"
DIST_ID="$(aws cloudfront list-distributions \
  --query "DistributionList.Items[?Comment=='$APP frontend'].Id | [0]" --output text)"
if [ -z "$DIST_ID" ] || [ "$DIST_ID" = "None" ]; then
  DIST_CONFIG="$(python3 - "$BUCKET" "$REGION" "$OAC_ID" "$APP" <<'PY'
import json, sys, time
bucket, region, oac, app = sys.argv[1:5]
origin_id = "s3-frontend"
print(json.dumps({
  "CallerReference": f"{app}-{int(time.time())}",
  "Comment": f"{app} frontend",
  "Enabled": True,
  "DefaultRootObject": "index.html",
  "PriceClass": "PriceClass_100",
  "HttpVersion": "http2and3",
  "Origins": {"Quantity": 1, "Items": [{
    "Id": origin_id,
    "DomainName": f"{bucket}.s3.{region}.amazonaws.com",
    "OriginAccessControlId": oac,
    "S3OriginConfig": {"OriginAccessIdentity": ""}}]},
  "DefaultCacheBehavior": {
    "TargetOriginId": origin_id,
    "ViewerProtocolPolicy": "redirect-to-https",
    "Compress": True,
    # AWS managed policy "CachingOptimized"
    "CachePolicyId": "658327ea-f89d-4fab-a63d-7e88639e58f6",
    "AllowedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"],
                       "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}}},
  "CustomErrorResponses": {"Quantity": 1, "Items": [
    {"ErrorCode": 403, "ResponsePagePath": "/index.html", "ResponseCode": "200", "ErrorCachingMinTTL": 10}]},
}))
PY
)"
  DIST_ID="$(aws cloudfront create-distribution-with-tags --distribution-config-with-tags \
    "$(python3 -c 'import json,sys; print(json.dumps({"DistributionConfig": json.loads(sys.argv[1]),
       "Tags": {"Items": [{"Key": "app", "Value": sys.argv[2]}]}}))' "$DIST_CONFIG" "$APP")" \
    --query Distribution.Id --output text)"
fi
CF_DOMAIN="$(aws cloudfront get-distribution --id "$DIST_ID" --query Distribution.DomainName --output text)"
FRONTEND_URL="https://$CF_DOMAIN"
log "Frontend URL $FRONTEND_URL"

aws s3api put-bucket-policy --bucket "$BUCKET" --policy "{
  \"Version\": \"2012-10-17\",
  \"Statement\": [{\"Sid\": \"CloudFrontRead\", \"Effect\": \"Allow\",
    \"Principal\": {\"Service\": \"cloudfront.amazonaws.com\"},
    \"Action\": \"s3:GetObject\", \"Resource\": \"arn:aws:s3:::$BUCKET/*\",
    \"Condition\": {\"StringEquals\": {\"AWS:SourceArn\": \"arn:aws:cloudfront::$ACCOUNT:distribution/$DIST_ID\"}}}]}"

log "Allow the frontend origin on the API (CORS_ORIGINS=$FRONTEND_URL)"
aws lambda update-function-configuration --function-name "$FUNCTION" --memory-size "$MEMORY_MB" --timeout 180 \
  --environment "$(lambda_env "$FRONTEND_URL")" >/dev/null
aws lambda wait function-updated-v2 --function-name "$FUNCTION"

log "Building the frontend against $API_URL"
BUILD_DIR="$(mktemp -d)"
cp -R "$REPO_DIR/frontend/." "$BUILD_DIR/"
rm -rf "$BUILD_DIR/node_modules" "$BUILD_DIR/build"
( cd "$BUILD_DIR" && npm ci --no-audit --no-fund --loglevel=error \
  && CI=false REACT_APP_API_URL="$API_URL" REACT_APP_MAX_UPLOAD_MB="$MAX_UPLOAD_MB" npm run build )
aws s3 sync "$BUILD_DIR/build" "s3://$BUCKET" --delete --cache-control "public,max-age=31536000,immutable" \
  --exclude index.html --exclude "*.json" --exclude "robots.txt"
aws s3 cp "$BUILD_DIR/build/index.html" "s3://$BUCKET/index.html" --cache-control "no-cache"
for f in "$BUILD_DIR"/build/*.json "$BUILD_DIR/build/robots.txt"; do
  [ -f "$f" ] && aws s3 cp "$f" "s3://$BUCKET/$(basename "$f")" --cache-control "no-cache"
done
rm -rf "$BUILD_DIR"
aws cloudfront create-invalidation --distribution-id "$DIST_ID" --paths "/index.html" >/dev/null

# ---------------------------------------------------------------- Budget alert
if [ -n "${BUDGET_EMAIL:-}" ]; then
  log "Monthly budget alert: \$$BUDGET_USD to $BUDGET_EMAIL"
  BUDGET_NAME="$APP-monthly"
  aws budgets delete-budget --account-id "$ACCOUNT" --budget-name "$BUDGET_NAME" >/dev/null 2>&1 || true
  aws budgets create-budget --account-id "$ACCOUNT" \
    --budget "{\"BudgetName\": \"$BUDGET_NAME\", \"BudgetLimit\": {\"Amount\": \"$BUDGET_USD\", \"Unit\": \"USD\"},
               \"TimeUnit\": \"MONTHLY\", \"BudgetType\": \"COST\"}" \
    --notifications-with-subscribers "[
      {\"Notification\": {\"NotificationType\": \"ACTUAL\", \"ComparisonOperator\": \"GREATER_THAN\", \"Threshold\": 50, \"ThresholdType\": \"PERCENTAGE\"},
       \"Subscribers\": [{\"SubscriptionType\": \"EMAIL\", \"Address\": \"$BUDGET_EMAIL\"}]},
      {\"Notification\": {\"NotificationType\": \"FORECASTED\", \"ComparisonOperator\": \"GREATER_THAN\", \"Threshold\": 100, \"ThresholdType\": \"PERCENTAGE\"},
       \"Subscribers\": [{\"SubscriptionType\": \"EMAIL\", \"Address\": \"$BUDGET_EMAIL\"}]}]"
fi

cat > "$OUT_FILE" <<OUT
REGION=$REGION
FRONTEND_URL=$FRONTEND_URL
API_URL=$API_URL
FUNCTION=$FUNCTION
ECR_REPO=$ECR_REPO
IMAGE_URI=$IMAGE_URI
BUCKET=$BUCKET
DISTRIBUTION_ID=$DIST_ID
OUT

log "Done"
echo "Frontend: $FRONTEND_URL  (a new CloudFront distribution takes 5-15 minutes to start serving)"
echo "API:      $API_URL  (try $API_URL/health; the first call after idle takes 10-30 s)"
echo "Outputs saved to $OUT_FILE. To remove everything: bash $REPO_DIR/deploy/aws-lambda/teardown.sh"
