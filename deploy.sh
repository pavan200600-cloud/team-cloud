#!/bin/bash
# Team Cloud - Tele-Consultation MVP deploy (Mumbai ap-south-1 only)
# Run from the tele-consultation-mvp folder.
# First time:  ./deploy.sh --guided
# After that:  ./deploy.sh
set -e
cd "$(dirname "$0")"

echo "== 1. Check tools =="
python3 --version
aws --version
sam --version

echo "== 2. Build =="
sam build

echo "== 3. Deploy =="
if [ "$1" = "--guided" ]; then
  sam deploy --guided
else
  sam deploy
fi

echo ""
echo "== 4. Copy the Outputs into frontend/config.js =="
echo "   HttpApiUrl      -> API_URL"
echo "   WebSocketUrl    -> WS_URL"
echo "   Then run: ./deploy-frontend.sh"
echo "   Then run: python seed.py"
