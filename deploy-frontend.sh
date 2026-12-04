#!/bin/bash
# Upload frontend to S3. Usage:
#   BUCKET=<bucket-from-sam-output> ./deploy-frontend.sh
# The bucket name is in the sam deploy Outputs as FrontendBucketName.
# CloudFront is NOT created by this MVP template - the S3 bucket is
# the hosting step. If you add CloudFront, run an invalidation after sync.
set -e
cd "$(dirname "$0")"
if [ -z "$BUCKET" ]; then
  echo "Set BUCKET first. Example:"
  echo "  BUCKET=tele-consultation-mvp-frontend-123456789012 ./deploy-frontend.sh"
  exit 1
fi
aws s3 sync frontend/ "s3://$BUCKET/" --delete
echo "Frontend uploaded to s3://$BUCKET/"
echo "Open the S3 website URL, or serve frontend/ locally for testing."
