#!/usr/bin/env python3
import os
import subprocess
import argparse
import sys

from process_utils import run_cmd

def main():
    parser = argparse.ArgumentParser(description="A.I.M. Batch Merge Utility - Merges all open fix/issue-* branches into the default branch.")
    parser.add_argument("--push", action="store_true", help="Automatically push default branch to origin after successful merges")
    args = parser.parse_args()

    print("--- A.I.M. BATCH MERGE AUTOMATION ---")

    # Determine default branch via exact ref match (#199)
    branch_res = run_cmd(
        ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/"],
        capture_output=True,
        text=True,
        check=False,
    )
    local_branches = {ln.strip() for ln in (branch_res.stdout or "").splitlines() if ln.strip()}
    default_branch = "master" if ("master" in local_branches and "main" not in local_branches) else "main"

    # Get all remote branches
    res = run_cmd(["git", "branch", "-r"], capture_output=True, text=True, check=True)
    branches = []
    for raw_line in res.stdout.splitlines():
        line = raw_line.strip()
        if not line or "->" in line:
            continue
        if line.startswith("origin/fix/issue-"):
            branches.append(line[len("origin/") :])

    if not branches:
        print("No open fix/issue-* branches found on origin.")
        sys.exit(0)

    print(f"Found {len(branches)} issue branches to merge.")

    print(f"\n[1/3] Preparing {default_branch} branch...")
    run_cmd(["git", "checkout", default_branch], check=True)
    run_cmd(["git", "pull", "origin", default_branch], check=True)

    failed_merges = []
    successful_merges = []

    print("\n[2/3] Executing sequential merges...")
    for branch in branches:
        print(f"  -> Merging {branch}...")
        try:
            # Merge the remote branch directly
            merge_res = run_cmd(
                ["git", "merge", f"origin/{branch}", "-m", f"Merge remote-tracking branch origin/{branch}"], 
                capture_output=True, text=True
            )
            
            if merge_res.returncode == 0:
                print(f"     [SUCCESS] Merged {branch}")
                successful_merges.append(branch)
            else:
                print(f"     [ERROR] Conflict detected in {branch}. Aborting this specific merge.")
                run_cmd(["git", "merge", "--abort"], check=False)
                failed_merges.append(branch)
        except Exception as e:
            print(f"     [FATAL] Failed to merge {branch}: {e}")
            run_cmd(["git", "merge", "--abort"], check=False)
            failed_merges.append(branch)

    print("\n--- MERGE SUMMARY ---")
    print(f"Successfully merged: {len(successful_merges)}")
    if failed_merges:
        print(f"Failed to merge (conflicts): {len(failed_merges)}")
        for f in failed_merges:
            print(f"  - {f}")

    if successful_merges and args.push:
        print(f"\n[3/3] Pushing unified {default_branch} branch to origin...")
        run_cmd(["git", "push", "origin", default_branch], check=True)
        print("[SUCCESS] All patches deployed to live repository.")
    elif successful_merges:
        print(f"\n[3/3] Skipped push. Run 'git push origin {default_branch}' manually when ready, or use --push flag next time.")

    if failed_merges:
        sys.exit(1)

if __name__ == "__main__":
    main()
