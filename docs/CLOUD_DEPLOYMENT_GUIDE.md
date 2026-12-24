# Step-by-Step Cloud Deployment Guide (First-Time Cloud VM + Firebase Spark + Vercel)

Follow these **4 simple stages** in order. Total time: ~20 minutes.

---

## Stage 1: Push Your Code to GitHub (2 Minutes)
1. Go to [github.com/new](https://github.com/new) and create a new repository named **`fhir-trial-screener`** (do NOT check "Add a README").
2. In your Mac Terminal (inside `fhir-trial-screener`), run:
   ```bash
   git init
   git add .
   git commit -m "Complete 9-step FHIR Clinical Trial Eligibility & DevSecOps pipeline"
   git branch -M main
   git remote add origin https://github.com/YOUR_GITHUB_USERNAME/fhir-trial-screener.git
   git push -u origin main
   ```
   *(Notice `.gitignore` automatically keeps `data/` and `secrets/` out of GitHub!)*

---

## Stage 2: Set Up Google Firebase — Free Spark Plan (3 Minutes)
1. Go to [console.firebase.google.com](https://console.firebase.google.com) → **Add project** → name it `fhir-trial-screener` (stays on **Spark Free Plan**).
2. **Enable Login (Auth):**
   - Left menu → **Build → Authentication → Get Started** → enable **Google** sign-in.
3. **Enable Audit Logbook (Firestore):**
   - Left menu → **Build → Firestore Database → Create database** → Start in **Production mode** → pick any US region.
4. **Get Your 2 Keys:**
   - **Frontend Keys (for Vercel):** Project Settings (gear icon) → **Your apps → Add Web App (`</>`)** → copy `apiKey`, `authDomain`, `projectId`, `appId`.
   - **Backend Admin Key (for Cloud VM FastAPI):** Project Settings → **Service accounts → Generate new private key** → saves a `.json` file on your Mac (keep this private; NEVER push it to GitHub!).

---

## Stage 3: Create Your First Free Cloud Linux VM (10 Minutes)

### Option A — Google Cloud Platform (GCP \$300 Free Trial — Easiest)
1. Go to [console.cloud.google.com](https://console.cloud.google.com) → **Compute Engine → VM instances → Create Instance**.
2. Pick these exact settings:
   - **Name:** `fhir-gateway-vm`
   - **Region:** `us-central1`
   - **Machine type:** `e2-medium` (**2 vCPU, 4 GB RAM** — remember our Step 9 benchmark proved we need ~2.3 GB RAM!)
   - **Boot disk:** Click **Change** → **Ubuntu 24.04 LTS**, Size: **30 GB**
   - **Firewall:** Check **Allow HTTP traffic** AND **Allow HTTPS traffic**
3. Click **Create**. Wait 30 seconds and note your VM's **External IP** (e.g. `34.123.45.67`).

### Connect & Install Docker on Your VM
1. In GCP Console, click the **SSH** button next to `fhir-gateway-vm` (opens a Linux terminal right in your browser!).
2. Run these commands inside the VM terminal:
   ```bash
   # Install Docker & Certbot (for free HTTPS)
   sudo apt-get update
   sudo apt-get install -y docker.io docker-compose-v2 git certbot
   sudo usermod -aG docker $USER
   newgrp docker

   # Clone your GitHub repo
   git clone https://github.com/YOUR_GITHUB_USERNAME/fhir-trial-screener.git
   cd fhir-trial-screener
   mkdir -p secrets
   ```
3. Upload your Firebase Service Account JSON to the VM (use the **Upload file** button in the top-right of the GCP SSH window), then move it:
   ```bash
   mv ~/your-firebase-key.json secrets/firebase-service-account.json
   ```

### Get a Free HTTPS Domain (DuckDNS + Let's Encrypt)
1. Go to [duckdns.org](https://www.duckdns.org) (sign in with Google) → create a free domain (e.g., `vishnu-fhir.duckdns.org`) and paste your VM's **External IP**.
2. Back in your VM SSH terminal, get your free SSL certificate:
   ```bash
   sudo certbot certonly --standalone -d vishnu-fhir.duckdns.org
   ```
3. Create `nginx/nginx.prod.conf` (copy `nginx/nginx.conf`, listen on `443 ssl`, point `ssl_certificate` to `/etc/letsencrypt/live/vishnu-fhir.duckdns.org/fullchain.pem` and `ssl_certificate_key` to `privkey.pem`, and uncomment `Strict-Transport-Security`).
4. Start all 5 containers on your Cloud VM:
   ```bash
   VERCEL_ORIGIN="https://YOUR-APP.vercel.app" \
     docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
   ```
5. Load 100 synthetic patients on your VM:
   ```bash
   bash scripts/generate_synthea.sh 100
   docker compose exec fastapi python3 scripts/load_patients.py
   ```

---

## Stage 4: Deploy Your Dashboard Live on Vercel (2 Minutes)
1. Go to [vercel.com/new](https://vercel.com/new) → **Import** your `fhir-trial-screener` GitHub repository.
2. **IMPORTANT:** Set **Root Directory** to **`frontend`**.
3. Open **Environment Variables** and add:
   - `NEXT_PUBLIC_API_URL` = `https://vishnu-fhir.duckdns.org`
   - `NEXT_PUBLIC_FIREBASE_API_KEY` = *(from Stage 2)*
   - `NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN` = *(from Stage 2)*
   - `NEXT_PUBLIC_FIREBASE_PROJECT_ID` = *(from Stage 2)*
   - `NEXT_PUBLIC_FIREBASE_APP_ID` = *(from Stage 2)*
4. Click **Deploy**!
5. Finally, add your new Vercel domain (`your-app.vercel.app`) to **Firebase Console → Authentication → Settings → Authorized domains** so Google Sign-In works live!

Your clinical trial screener is now **100% LIVE on the internet with HTTPS, Firebase Auth, ClamAV, HAPI FHIR, and PostgreSQL!**
