# Brady’s WebBox

A one-button download page for [bradytachy.com](https://bradytachy.com/). The current download is **360p-watermark.mp4**, a 524,922-byte video selected from the Mac’s Downloads folder. A copy ships with the GitHub Pages site, so the button works while the Mac is asleep or away from home. [Download the published video](https://bradytachy.com/downloads/360p-watermark.mp4)

For larger files or folders, the page can link directly to the Mac at `download.bradytachy.com`. A reachable Mac source takes priority. The published video is available immediately, including with JavaScript disabled. The public interface has one download and no directory browser or upload form.

## Publish the page

The static site is `index.html`, `site.css`, `site.js`, and the selected video in `downloads/`. It has no build step or third-party assets. GitHub Pages already builds this repository from the root of `master`. The default development branch is `main`. The root `CNAME` contains `bradytachy.com`. After committing a website update on `main`, publish the same revision to both branches with the command below. GitHub starts the Pages deployment automatically. [Repository Pages settings](https://github.com/bradytachy/Bradys-WebBox/settings/pages) · [Deployment history](https://github.com/bradytachy/Bradys-WebBox/actions)

```sh
git push --atomic origin main:main main:master
```

For a domain purchased through iCloud, Cloudflare can reserve the root hostname for a parking page. If the DNS table shows a locked CNAME to `default-page.registrar.cloudflare.com`, open **Manage domains → bradytachy.com → Manage → Configuration → Landing Page** and select **Disable**. [Cloudflare’s iCloud domain guide](https://developers.cloudflare.com/registrar/account-options/icloud-domains/#disable-landing-page)

In Cloudflare DNS, use these website address records for the root domain. You can add them individually or use **Import** with [github-pages.zone](dns/github-pages.zone) and turn off proxying for imported records. Scope the edits to the apex website. IceMiceTV has its own hostname and iCloud Mail has separate MX, TXT and DKIM records.

| Type | Name | IPv4 address | Proxy |
| --- | --- | --- | --- |
| A | `@` | `185.199.108.153` | DNS only |
| A | `@` | `185.199.109.153` | DNS only |
| A | `@` | `185.199.110.153` | DNS only |
| A | `@` | `185.199.111.153` | DNS only |

When GitHub’s domain check passes and the certificate is ready, enable **Enforce HTTPS**. Check `https://bradytachy.com/` from a phone on cellular. [GitHub’s custom-domain guide](https://docs.github.com/en/pages/configuring-a-custom-domain-for-your-github-pages-site/managing-a-custom-domain-for-your-github-pages-site) · [Cloudflare DNS records](https://dash.cloudflare.com/?to=/:account/bradytachy.com/dns/records)

## Start the Mac download server

### Run in the background automatically

Use Python 3.9+ on the Mac. Stop a currently running manual WebBox launcher with **Control-C** once, then run this from the repository folder or double-click **Install-WebBox-Service.command** in Finder:

```sh
./Install-WebBox-Service.command
```

The installer starts WebBox immediately and installs a macOS **LaunchAgent**. WebBox runs independently of Terminal, starts whenever you log in, and restarts automatically if its process exits. You can close the installer window after it reports a healthy download. After a reboot, log in to start the service; logging out stops it. Locking the screen keeps your login session active. [Apple’s launchd guide](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html)

On the first installation, WebBox copies `~/Downloads/360p-watermark.mp4` into its own serving folder. If that file is absent, it uses the published video bundled with the repository. The original file is retained. This avoids relying on a background process having permission to read Downloads. The copy is a snapshot: replacing the original in Downloads does not update it automatically. [Apple’s file-access controls](https://support.apple.com/guide/mac-help/control-access-to-files-and-folders-on-mac-mchld5a35146/mac)

The application is copied to `~/Library/Application Support/Bradys-WebBox/app`, so moving or removing the original checkout does not break the service. Its selected source and optional Caddy setting survive reinstalling. Logs are kept under `~/Library/Logs/Bradys-WebBox`. The installer uses your account, requires no `sudo`, and retains the existing `caffeinate -i` idle-sleep prevention while WebBox runs. Lid behavior follows your Mac’s power settings.

Open `http://127.0.0.1:8767/` for the local preview. Manage the installed copy with:

```sh
"$HOME/Library/Application Support/Bradys-WebBox/app/WebBox-Service.command" status
```

Replace `status` with any action below. You can also run `./WebBox-Service.command ACTION` from the checkout.

| Action | Result |
| --- | --- |
| `status` | Show service state and test that the selected download can actually be read. |
| `restart` | Restart the installed WebBox service and its managed Caddy proxy, if enabled. |
| `stop` | Unload the managed services for this login session; they start again at the next login. |
| `start` | Load the installed services again and check WebBox. |
| `logs` | Show recent service logs. |
| `uninstall` | Stop the services and remove their login registration. Keep the selected files, application, logs, and Caddy data. |

If the installer reports a port conflict, stop the existing manual WebBox window before retrying. It does not terminate unrelated processes. If a selected source becomes unavailable, `status` reports the problem; use `logs` to inspect it and select a readable source using the instructions below.

### Start manually for one session

```sh
./Start-WebBox.command
```

The manual launcher's default live source is `~/Downloads/360p-watermark.mp4`. It keeps the Mac awake during idle time and runs until you stop it with Control-C. Stop the background service before using the manual launcher on the same port.

### Keep the public HTTPS proxy running

To make the Mac reachable from outside the house, point a **DNS-only A record** named `download` to the router’s public IPv4 address. Forward TCP ports 80 and 443 to the Mac running Caddy. If an existing reverse proxy already owns those ports, add an HTTPS host rule there for `download.bradytachy.com` and send it to WebBox. The bundled setup runs Caddy and WebBox on the same Mac.

To run both WebBox and Caddy in the background, install Caddy if needed, stop the old manual Caddy window with Control-C, and enable its dedicated LaunchAgent:

```sh
brew install caddy
./Install-WebBox-Service.command --with-caddy
```

From an installed copy, use:

```sh
"$HOME/Library/Application Support/Bradys-WebBox/app/WebBox-Service.command" install --with-caddy
```

The Caddy option uses this project's `Caddyfile` and its own writable data and configuration directories under WebBox’s Application Support folder. It does not replace a shared Homebrew Caddy configuration or migrate an existing instance’s certificates. Caddy obtains certificates for this installation when DNS and inbound ports are reachable, then renews them. Existing listeners on ports 80, 443, or Caddy's admin port 2019 must be stopped or managed separately before enabling this option. [Caddy service execution](https://caddyserver.com/docs/getting-started#start-stop-run) · [Caddy storage locations](https://caddyserver.com/docs/conventions#file-locations)

The default installation manages the local Python server. Public downloads also require a working HTTPS proxy. The status check verifies the local service; check `https://download.bradytachy.com/status` from a phone on cellular to verify the complete public path. Direct hosting requires a reachable public address and inbound ports. Update the `download` record if your public address changes. The page’s source and the download hostname are independent. [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https) · [Cloudflare DNS-only records](https://developers.cloudflare.com/dns/proxy-status/)

## Change the download

Treat every selection as public. Use a dedicated staging folder, review its full contents and remove unrelated files. The installer and the download index reject whole personal folders, hidden source paths, hard-linked files and common key, credential and database names. Hidden children and symbolic links inside a collection stay excluded. Checks run again on reindex. Renamed secrets and files inside archives still need manual review. Keep the previously working selection until the new one passes validation.

Select **one file or one folder**. You can drag a Finder item into Terminal to supply its full path. An existing archive, disk image, or other regular file keeps its original filename. A folder becomes one uncompressed `.tar` containing its visible files and subdirectories. Links, hidden entries, and special files are skipped. For an iCloud source, choose **Keep Downloaded** in Finder first.

For the background service, refresh the stored video or copy another single file into WebBox's serving folder:

```sh
"$HOME/Library/Application Support/Bradys-WebBox/app/WebBox-Service.command" install --copy-source "$HOME/Downloads/360p-watermark.mp4"
```

To share a large file or folder **in place**, omit `--copy-source`:

```sh
./Install-WebBox-Service.command "/absolute/path/to/the/item"
```

The selected location must remain available and readable to the background service. A folder in `~/Public` is one option for files you intend to share. Downloads, Desktop, Documents, iCloud Drive, and external volumes can have additional macOS privacy restrictions. The installer tests an actual read after launch and reports failures. Copying a single file with `--copy-source` avoids depending on continued access to its original location; it uses additional disk space. Folder sources are never copied automatically.

For the manual launcher, stop it with Control-C and run:

```sh
./Start-WebBox.command "/absolute/path/to/the/item"
```

The same command without the macOS launcher is `python3 webbox.py "/absolute/path/to/the/item"`. A service manager can supply `WEBBOX_SOURCE` instead. The next page load picks up the selection when the Mac is reachable. To update the small offline copy, replace the published file under `downloads/`, update its name and size in `index.html` if needed, and push the revision. Keep multi-gigabyte payloads on the Mac.

## Large transfers

WebBox sets the response length, streams 256 KiB at a time, and supports HTTP byte ranges. A folder uses a seekable tar index in memory. Even a resume near the end reads just the requested region from disk. The server creates no second archive and imposes no application-level file-size cap. Disk capacity, network uptime and the Mac’s upload speed determine what can be delivered. A recipient needs enough free space for the download and any extracted files.

For a live Mac download, the button links to a specific version. Replacing the source gives it a new link. If the source changes during a transfer, reopen the page to get the current version. For a stable source, a terminal download can be resumed with the same versioned URL copied from the button.

```sh
curl --fail --location --continue-at - --output "collection.tar" "PASTE_THE_BUTTON_URL_HERE"
```

Use `curl -I https://download.bradytachy.com/download` to check the live source’s size, filename, ETag, and range support without transferring the file. The published video has SHA-256 `fdc2502c06cd4374e255c1f2c24e6a155b81c3415ff78e157a945989668f9f8a`. [HTTP range requests](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Range_requests)

## Development

```sh
python3 -m unittest discover -s tests -v
```

The tests cover archive extraction, single-file downloads, interrupted transfers, changed sources, the video fallback, and service installation failure recovery. After a push to `main`, **Check WebBox** runs the tests and compares the public HTML, CSS, JavaScript and full video over HTTPS against that revision. **Check macOS service** also runs an actual LaunchAgent installation on a clean macOS runner, checks recovery after process termination, and exercises stop/start/restart/uninstall. The checks can be run from the repository’s Actions tab. The [MIT License](LICENSE) applies to the website software.
