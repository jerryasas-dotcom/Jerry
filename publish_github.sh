#!/bin/bash
# 沖浪：一鍵上傳到 GitHub 並開啟 GitHub Pages
# 用法：bash publish_github.sh            （repo 名稱預設 chonglang）
#       bash publish_github.sh 你想要的名稱
set -e
cd "$(dirname "$0")"
REPO="${1:-chonglang}"

if ! command -v git >/dev/null 2>&1; then
  echo "❌ 找不到 git，請先執行：xcode-select --install"; exit 1
fi
if ! command -v gh >/dev/null 2>&1; then
  echo "❌ 找不到 GitHub CLI。請先安裝：brew install gh"
  echo "   （沒有 Homebrew 的話，請改用 GITHUB_設定教學.md 的「方法 B：網頁上傳」）"; exit 1
fi
if ! gh auth status >/dev/null 2>&1; then
  echo "👉 第一次使用，請依畫面指示登入 GitHub（會開瀏覽器）"
  gh auth login --web --git-protocol https
fi

[ -d .git ] || git init -b main
USER_NAME=$(gh api user -q .login)
HAS_REMOTE=0
if git remote get-url origin >/dev/null 2>&1; then
  HAS_REMOTE=1
  git add -A && git commit -m "沖浪 本機變更 $(date +'%Y-%m-%d %H:%M')" >/dev/null 2>&1 || true
  # 先拿 GitHub Actions 更新過的名單，避免衝突（衝突時以 GitHub 上的網站資料為準）
  git pull --rebase -X theirs origin main || { echo "❌ 同步失敗，請把畫面訊息貼給 Claude"; exit 1; }
fi

# 網站資料（若本機有新的選股結果）
if ls output/*_多方候選_點位.csv >/dev/null 2>&1; then python3 export_web.py; fi
git add -A
git commit -m "沖浪 更新 $(date +'%Y-%m-%d %H:%M')" >/dev/null 2>&1 || echo "（沒有新變更）"

if [ "$HAS_REMOTE" = "1" ]; then
  git push -u origin main
else
  gh repo create "$REPO" --public --source=. --remote=origin --push
  echo "⏳ 開啟 GitHub Pages…"
  gh api -X POST "repos/$USER_NAME/$REPO/pages" -f "source[branch]=main" -f "source[path]=/docs" >/dev/null \
    && echo "✅ Pages 已開啟" || echo "（Pages 可能已經開啟，或請到 Settings → Pages 手動設定 main / docs）"
fi

echo ""
echo "🌐 網站網址（第一次約需 1～2 分鐘才會生效）："
echo "   https://$USER_NAME.github.io/$REPO/"
echo "📋 Actions（每日自動選股）：https://github.com/$USER_NAME/$REPO/actions"
