# GitHub Actions Setup - Auto Build .exe

## 🎯 What This Does

GitHub Actions automatically builds your `.exe` in the cloud:
- ✅ Every time you push code
- ✅ Automatically downloads dependencies
- ✅ Automatically downloads Whisper model
- ✅ Automatically builds standalone .exe
- ✅ You just download the .exe!

**Result**: Zero setup on your PC needed!

---

## 🚀 Setup Steps

### Step 1: Create GitHub Account (if you don't have)
- Go to https://github.com/signup
- Create free account

### Step 2: Create New Repository
- https://github.com/new
- Name: `MeetingRecorder`
- Description: "Offline Windows webcam meeting auto-recorder"
- Public (anyone can download) or Private (only you)
- Click "Create repository"

### Step 3: Upload Code to GitHub

**Option A: Using Git Command Line**

```bash
cd C:\Users\YourName\Desktop\BSL PS\MeetingRecorder

# Initialize git
git init
git add .
git commit -m "Initial commit"

# Add remote (replace USERNAME with your GitHub username)
git remote add origin https://github.com/USERNAME/MeetingRecorder.git
git branch -M main
git push -u origin main
```

**Option B: Using GitHub Desktop (Easier)**
1. Download GitHub Desktop: https://desktop.github.com/
2. Click "File" → "Clone repository"
3. Paste: `https://github.com/USERNAME/MeetingRecorder.git`
4. Clone to your folder
5. Copy all MeetingRecorder files there
6. Commit and push

### Step 4: Verify Workflow

Go to: `https://github.com/USERNAME/MeetingRecorder/actions`

You should see:
- ✅ "Build Standalone EXE" workflow
- ✅ Green checkmark (build succeeded)
- ⏳ Takes ~15 minutes

### Step 5: Download Your .exe

**Option A: From Artifacts**
1. Click the successful workflow run
2. Scroll down to "Artifacts"
3. Download `MeetingRecorder-XXXX.zip`
4. Extract `MeetingRecorder.exe`
5. Done! Just double-click to run!

**Option B: Create Release (for GitHub Releases)**

Tag your commit to trigger automatic release:

```bash
git tag v1.0.0
git push origin v1.0.0
```

Then:
1. Go to: `https://github.com/USERNAME/MeetingRecorder/releases`
2. Click the new release
3. Download `MeetingRecorder.exe`

---

## 📊 Build Status

After setup, every push will:

```
Push to GitHub
    ↓
GitHub Actions runs build.yml
    ↓
Installs Python (temporary)
    ↓
Downloads dependencies (5 min)
    ↓
Downloads Whisper model (5 min)
    ↓
Builds .exe with PyInstaller (10 min)
    ↓
Uploads artifact OR creates release
    ↓
You download MeetingRecorder.exe (~300 MB)
    ↓
Run on ANY Windows PC - no setup needed! ✓
```

---

## 🎯 Workflow File Included

The file `.github/workflows/build.yml` is already in your repository.

It automatically:
- ✅ Installs Python 3.11
- ✅ Downloads all packages from `requirements.txt`
- ✅ Downloads Whisper "base" model (142 MB)
- ✅ Runs `build_standalone.bat` equivalent
- ✅ Creates `.exe` (~300-350 MB)
- ✅ Uploads as artifact (or release if tagged)

---

## 📝 Making Changes

After initial setup, you can keep developing:

```bash
# Make changes to code
# Edit files...

# Push to GitHub
git add .
git commit -m "Fixed bug in detection"
git push

# GitHub Actions automatically rebuilds!
# Download latest .exe from artifacts/releases
```

**Every commit = automatic .exe build!**

---

## 🔄 Update Whisper Model

Want a different model? Edit `.github/workflows/build.yml`:

```yaml
# Line ~39 - Change 'base' to:
# 'tiny' (75 MB, fastest)
# 'base' (142 MB, recommended)
# 'small' (466 MB, better quality)
# 'medium' (1.5 GB, high quality)
```

Then push → GitHub rebuilds with new model!

---

## 🆘 Troubleshooting

### Build fails

1. Check logs: GitHub → Actions → Click failed workflow
2. See error message
3. Common issues:
   - `requirements.txt` missing
   - Spec file path wrong
   - GitHub token issue

### Can't download artifact

1. Wait for build to complete (green checkmark)
2. Click the workflow run
3. Scroll down to "Artifacts"
4. Click to download

### Model download fails

Network timeout is common. GitHub retries automatically.
If still fails, increase timeout in `build.yml`:

```yaml
timeout-minutes: 60  # Add this line
```

### EXE not signed

Normal for auto-built .exe. When Windows shows warning:
1. Click "More info"
2. Click "Run anyway"
3. First run only (Windows Defender scan)

---

## 🔐 Security

- ✅ Your source code is private (if repo is private)
- ✅ GitHub Actions runs on Microsoft servers
- ✅ Build logs are encrypted
- ✅ `.exe` is scanned by GitHub security
- ✅ Artifacts auto-delete after 30 days

---

## 💡 Advanced: Version Tags

Create versions automatically:

```bash
# Tag as v1.0.0
git tag -a v1.0.0 -m "First stable release"
git push origin v1.0.0

# GitHub automatically:
# - Builds .exe
# - Creates release
# - Attaches .exe to release
# - You can share release link!
```

---

## 🎉 You're Done!

Now whenever you push code:
1. GitHub Actions builds automatically
2. `.exe` is ready within 20 minutes
3. You download and use - **ZERO setup on your PC!**

No Python. No installation. Just `.exe`! 🚀

---

## Example Workflow

```
Day 1: Upload code → GitHub builds → Download .exe
Day 2: Bug found → Fix code → git push → GitHub auto-rebuilds → Download new .exe
Day 3: Release v1.0.0 → Tag commit → GitHub creates release → Share link with users
...
Forever: Keep building, keep downloading, no setup ever needed!
```

---

**Next Steps:**
1. Create GitHub account
2. Create repository
3. Upload this code
4. Wait for build (check Actions tab)
5. Download `.exe` from artifacts
6. Run on your PC - done! ✨

Questions? Check GitHub documentation: https://docs.github.com/actions
