# Brady’s WebBox

A one-button download page for [bradytachy.com](https://bradytachy.com/). GitHub Pages hosts the page. When a file is available, the recipient clicks **Download** and the Mac sends the bytes directly from `download.bradytachy.com`. The page remains available when the Mac is asleep or the source is empty.

**The download source starts unset.** The initial page says **No file shared yet** and the button is disabled. A visitor cannot browse the Mac, upload files, or pick a server path.

## Publish the page

The static site is `index.html`, `site.css`, and `site.js`. It has no build step or third-party assets. GitHub Pages already builds this repository from the root of `master`. The default development branch is `main`. The root `CNAME` contains `bradytachy.com`. After committing a website update on `main`, publish the same revision to both branches with the command below. GitHub starts the Pages deployment automatically. [Repository Pages settings](https://github.com/bradytachy/Bradys-WebBox/settings/pages) · [Deployment history](https://github.com/bradytachy/Bradys-WebBox/actions)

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

Use Python 3.9+ on the Mac. From the repository folder, run the launcher or double-click it in Finder.

```sh
./Start-WebBox.command
```

Open `http://127.0.0.1:8767/` for the local preview. The launcher keeps the Mac awake during idle time while it runs. Keep the Mac powered, its lid open, and the launcher running when serving a download.

To make the Mac reachable from outside the house, point a **DNS-only A record** named `download` to the router’s public IPv4 address. Forward TCP ports 80 and 443 to the Mac running Caddy. If an existing reverse proxy already owns those ports, add an HTTPS host rule there for `download.bradytachy.com` and send it to WebBox. The bundled setup runs Caddy and WebBox on the same Mac.

```sh
brew install caddy
sudo "$(command -v caddy)" run --config "$PWD/Caddyfile" --adapter caddyfile
```

Run Caddy in a second Terminal window. It obtains and renews the HTTPS certificate. Direct hosting requires a reachable public address and inbound ports. Update the `download` record if your public address changes. The page’s source and the download hostname are independent. [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https) · [Cloudflare DNS-only records](https://developers.cloudflare.com/dns/proxy-status/)

## Choose the download later

Stop the launcher with Control-C, then pass **one file or one folder**. You can drag a Finder item into Terminal to supply its full path. An existing archive, disk image, or other regular file keeps its original filename. A folder becomes one uncompressed `.tar` containing its visible files and subdirectories. Links, hidden entries, and special files are skipped. For an iCloud source, choose **Keep Downloaded** in Finder first.

```sh
./Start-WebBox.command "/absolute/path/to/the/item"
```

The same command without the macOS launcher is `python3 webbox.py "/absolute/path/to/the/item"`. A service manager can supply `WEBBOX_SOURCE` instead. Starting with neither a path nor that variable returns the site to its empty state. The next page load picks up the selection.

## Large transfers

WebBox sets the response length, streams 256 KiB at a time, and supports HTTP byte ranges. A folder uses a seekable tar index in memory. Even a resume near the end reads just the requested region from disk. The server creates no second archive and imposes no application-level file-size cap. Disk capacity, network uptime and the Mac’s upload speed determine what can be delivered. A recipient needs enough free space for the download and any extracted files.

The button links to a specific version. Replacing the source gives it a new link. If the source changes during a transfer, reopen the page to get the current version. For a stable source, a terminal download can be resumed with the same versioned URL copied from the button.

```sh
curl --fail --location --continue-at - --output "collection.tar" "PASTE_THE_BUTTON_URL_HERE"
```

Use `curl -I https://download.bradytachy.com/download` to check file size, filename, ETag, and range support without transferring the file. With no source configured, `/status` returns `{"available": false}` and `/download` returns HTTP 503. [HTTP range requests](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Range_requests)

## Development

```sh
python3 -m unittest discover -s tests -v
```

The tests cover archive extraction, single-file downloads, interrupted transfers, changed sources, and the empty state. After a push to `main`, **Check WebBox** runs the tests and checks the public HTML, CSS and JavaScript over HTTPS against that revision. The same check can be run from the repository’s Actions tab. Code is licensed under the [MIT License](LICENSE).
