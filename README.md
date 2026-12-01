# Offload Tool

A Linux utility for moving ordinary data directories from a fast home filesystem to a shared NTFS data disk using persistent bind mounts. Original paths remain unchanged, so Python, Git and recursive rsync can access the actual files. Designed for Ubuntu 22.04 with Bash, systemd and a separate HDD. No project-specific directory layout is required.

## 1. Prepare a new workstation

Install Ubuntu on the SSD. For a dual-boot system, create an NTFS data partition on the HDD using Windows Disk Management **only if it is empty or backed up**. Preserve the Windows and EFI partitions. Disable Windows Fast Startup and hibernation (`powercfg /h off` in an administrator Windows command prompt). Do not force-mount a dirty or hibernated NTFS volume.

In Ubuntu:

```bash
sudo apt update
sudo apt install python3 rsync ntfs-3g util-linux
lsblk -o NAME,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINTS
id
sudo mkdir -p /mnt/data
sudo cp -a /etc/fstab /etc/fstab.pre-offload
sudo nano /etc/fstab
```

Add the following line once, replacing the UUID and UID/GID with those of the new machine (do not edit existing system entries):

```fstab
UUID=YOUR_HDD_UUID /mnt/data ntfs-3g defaults,uid=1000,gid=1000,dmask=0022,fmask=0133,nofail 0 0
```

```bash
sudo systemctl daemon-reload
sudo mount -a
findmnt --mountpoint /mnt/data
df -h /mnt/data
```

Confirm the correct device is mounted read/write **before** testing writes:

```bash
testfile=$(mktemp /mnt/data/offload-test.XXXXXX) && rm -- "$testfile"
mkdir -p ~/projects /mnt/data/projects
ln -s /mnt/data ~/Data # optional, only if ~/Data does not already exist
```

Reboot when convenient and verify the mount again. `findmnt --verify` may report an ntfs-3g versus ntfs type mismatch; actual mount success and correct device identity must still be checked.

## 2. Install commands

From this repository:

```bash
bash install.sh
```

Add these lines to `~/.bashrc` once, replacing the UUID with the actual HDD UUID:

```bash
export PATH="$HOME/.local/bin:$PATH"
export OFFLOAD_UUID="YOUR_HDD_UUID"
```

Open a new Bash shell, then run `offload --help` and `offload-list`. Do not run the utility itself with sudo; it requests elevation for mount operations only. The installer refuses to overwrite existing commands. To upgrade an existing copy after reviewing changes, back up the installed script and run `install -m 755 offload-tool.py ~/.local/bin/offload-tool`.

## 3. Test before using real data

```bash
mkdir -p ~/projects/offload_demo/output
cd ~/projects/offload_demo
printf 'test\n' > output/example.txt
offload --dry-run output
offload output
offload-status output
findmnt --mountpoint "$PWD/output"
cat /mnt/data/projects/offload_demo/output/example.txt
```

The utility copies and checks file contents, renames the SSD original to a hidden backup, mounts the HDD directory, and adds a managed fstab entry with a dependency on `/mnt/data`. Keep the SSD backup until you have verified the result and reboot persistence. If you retain it, no SSD space is reclaimed until you remove that backup yourself. After reboot, use `offload-verify` and inspect the file. Then test `restore --dry-run output` and `restore output`; restoration retains a hidden HDD backup. Do not use a real project until this full test works.

## 4. Daily usage

| Command | Action |
|---|---|
| `offload folder` | Move an eligible directory under home to the HDD |
| `offload --dry-run folder` | Validate and preview |
| `restore folder` | Copy back to SSD and remove managed bind mount |
| `restore --dry-run folder` | Preview restoration |
| `offload-status folder` | Report filesystem or managed mount health |
| `offload-list` | List managed mounts and health |
| `offload-verify` | Verify managed mounts (nonzero exit on failure) |

Absolute paths are supported. Example: `~/projects/example/results` maps to `/mnt/data/projects/example/results`. `~/Data` is a shortcut, not a valid offload source. The command accepts arbitrary eligible folders; it is not restricted to datasets/results. Existing destinations are rejected. Manually created bind mounts are not automatically adopted.

## 5. Git, copies and backups

Git sees mounted files as ordinary files; ignored files remain ignored. Git push/pull includes only tracked files, and committed data still occupies Git object storage on the SSD. Do not put `.git` or software environments on NTFS with this utility. For portable copies to a new empty destination on a mounted backup disk:

```bash
offload-verify
rsync -avh ~/projects/example/ /path/to/backup/example/
```

Do not use `--one-file-system` when exporting a project spanning multiple filesystems. Check all mounts and rsync's exit status before relying on the copy. Git does not record mount configuration. Back up ignored data separately; shared storage is not itself a backup.

## 6. Limits and recovery

Stop all programs accessing the folder before migration, including background jobs. The tool is for ordinary data files, not arbitrary Linux filesystem metadata: NTFS uses fixed permissions, and ownership, ACLs, extended attributes and other metadata are not preserved. It rejects executable files, symbolic links, hard links, special files, protected directories and certain Windows-incompatible names. A whole Git repository is deliberately rejected. The root-owned mode-000 placeholder blocks ordinary writes if a mount fails, but does not protect against privileged writes or a user replacing the placeholder. Never run experiments or Git operations against a failed mount. Check `offload-verify` after boot.

If interrupted, **do not delete either copy**. Inspect `findmnt`, `/etc/fstab`, and the hidden `.*.ssd-backup-*`, `.*.restore-stage-*`, or `.*.hdd-backup-*` directories. The tool prints recovery locations for failures during mount changes. Earlier copy failures can leave a partial destination; inspect it before retrying. Backups of fstab are in `/etc/fstab.offload-*.bak`. Restore fstab only after checking subsequent edits, then run `sudo systemctl daemon-reload`. Do not blindly mount over a nonempty directory or recursively delete a mount target. Recovery is manual; the operation is not fully transactional. Keep independent backups.

To uninstall commands, restore managed folders first (or retain their mount configuration intentionally), then remove the five command symlinks and `~/.local/bin/offload-tool`. Remove the optional Bash exports if no longer needed. Do not delete the HDD data or fstab entries blindly.

## 7. Verification status

The underlying manual bind-mount, Git staging, rsync export and reboot workflow was exercised on an Ubuntu workstation. The packaged script has not been tested end-to-end with privileged mounts in the packaging environment. Treat it as an initial version and validate with the dummy test above.
