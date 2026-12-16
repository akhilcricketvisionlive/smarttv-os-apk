import subprocess, time, re

MAX_RETRIES = 5

def run(cmd):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True).stdout.strip()

def apply_fix(log_text):
    with open("buildozer.spec", "r") as f:
        spec = f.read()
    
    fixed = False
    if ("PIL" in log_text or "Pillow" in log_text) and "pillow==" not in spec:
        spec = re.sub(r'\bpillow\b', 'pillow==10.2.0', spec)
        print("Fix applied: Pinned pillow==10.2.0", flush=True)
        fixed = True

    if ("kivy" in log_text.lower() and "error:" in log_text.lower()) and "kivy==" not in spec:
        spec = re.sub(r'\bkivy\b', 'kivy==2.3.0', spec)
        print("Fix applied: Pinned kivy==2.3.0", flush=True)
        fixed = True

    if "No toolchains found in the NDK" in log_text or "aidl" in log_text:
        if "android.ndk = 25b" not in spec:
            spec += "\nandroid.ndk = 25b\n"
            print("Fix applied: Set android.ndk = 25b", flush=True)
            fixed = True

    if fixed:
        with open("buildozer.spec", "w") as f:
            f.write(spec)
        run('git config user.email "bot@termux.local" && git config user.name "Termux AutoFix"')
        run('git add buildozer.spec && git commit -m "Auto-fix buildozer.spec" && git push')
        return True
    return False

for attempt in range(1, MAX_RETRIES + 1):
    print(f"\n--- പരിശോധന {attempt}/{MAX_RETRIES} ---", flush=True)
    while True:
        status = run("gh run list -L 1 --json status,conclusion,databaseId")
        if not status:
            print("GitHub-ൽ നിന്ന് വിവരങ്ങൾ കിട്ടുന്നില്ല, 30 സെക്കൻഡ് കഴിഞ്ഞ് നോക്കാം...", flush=True)
            time.sleep(30)
            continue
        if '"status":"completed"' in status:
            break
        print("ബിൽഡ് നടന്നുകൊണ്ടിരിക്കുന്നു... 2 മിനിറ്റ് കഴിഞ്ഞ് വീണ്ടും നോക്കാം.", flush=True)
        time.sleep(120)

    run_id = re.search(r'"databaseId":(\d+)', status).group(1)
    if '"conclusion":"success"' in status:
        print("\n✅ APK ബിൽഡ് വിജയിച്ചു! GitHub Actions-ൽ APK തയ്യാറായിട്ടുണ്ട്.\a", flush=True)
        break
    else:
        print(f"❌ ബിൽഡ് ഫെയിൽ ആയി (Run ID: {run_id}). ലോഗ് പരിശോധിക്കുന്നു...", flush=True)
        logs = run(f"gh run view {run_id} --log-failed")
        with open("last_error.log", "w") as f:
            f.write(logs[-15000:])
        if apply_fix(logs):
            print("🔧 പരിഹാരം അപ്‌ലോഡ് ചെയ്തു. പുതിയ ബിൽഡ് തുടങ്ങാൻ 30 സെക്കൻഡ് കാത്തിരിക്കുന്നു...", flush=True)
            time.sleep(30)
        else:
            print("⚠️ Auto-Fix പരാജയപ്പെട്ടു. പുതിയ എറർ ആണ്. last_error.log പരിശോധിക്കുക.\a", flush=True)
            break
