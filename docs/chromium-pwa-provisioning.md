# Provisioning a Chromium PWA from the command line

**For a managed PWA install on Linux, deploy `WebAppInstallForceList` and start the full browser with the kiosk user's persistent profile.** If the kiosk only needs an app window showing a URL without tabs or an address bar, use `--app=URL`; that does not install anything. If machine policy is unavailable or the install should be user-removable, the experimental DevTools Protocol can perform a non-policy install. [Policy definition][policy] · [Startup code][app-mode] · [PWA protocol][cdp]

## Managed installation with Ansible

1. Write a JSON policy file as root. The path is compiled into the browser; it is not relative to the executable or the profile. Use the row for the actual build, not the name of its binary. These are current upstream paths; downstream or older builds can differ. The Linux browser loads this source at **machine** scope even though web apps install **per profile**. An alternate profile does not make policy private to that instance. [Compiled paths][policy-path] · [Linux policy provider][policy-provider] · [Managed JSON loader][policy-loader] · [Policy definition][policy]

   | Browser build                                  | Managed JSON directory on Linux                 |
   | ---------------------------------------------- | ----------------------------------------------- |
   | Unbranded Chromium                             | `/etc/chromium/policies/managed/`               |
   | Google Chrome                                  | `/etc/opt/chrome/policies/managed/`             |
   | Chrome for Testing (current upstream branding) | `/etc/opt/chrome_for_testing/policies/managed/` |

   For unbranded Chromium, an example file is `/etc/chromium/policies/managed/oktomusic.json`. Use the real HTTPS install page; omit `install_as_shortcut` for a normal manifest-based install. The policy installs without interaction, users cannot remove the managed app, and the default launch container is a tab unless set to `window`. `create_desktop_shortcut` requests an extra Linux desktop shortcut; set it to `true` only if a desktop icon is wanted. Neither the policy nor the shortcut setting starts the kiosk window. [Policy definition][policy] · [Policy option mapping][policy-options]

   ```json
   {
     "WebAppInstallForceList": [
       {
         "url": "https://music.example.org/",
         "default_launch_container": "window",
         "create_desktop_shortcut": false
       }
     ]
   }
   ```

   Save the example as `oktomusic.json`, then install it as root (or have Ansible manage the directory and file with the same permissions):

   ```sh
   install -d -m 0755 /etc/chromium/policies/managed
   install -m 0644 oktomusic.json /etc/chromium/policies/managed/oktomusic.json
   ```

2. Start the **full** browser under the unprivileged kiosk account with the same user-data directory and profile that the runtime launcher will use. For example, from a working Wayland session (Cage supplies it when launching the command as its client):

   ```sh
   /usr/bin/chromium --ozone-platform=wayland --no-first-run \
     --user-data-dir=/var/lib/oktomusic-kiosk/chromium \
     --profile-directory=Default about:blank
   ```

   The example assumes Ansible creates the profile directory as writable by `oktomusic-kiosk`. Profile startup triggers policy application; the JSON file alone does not install anything. On builds with `--refresh-platform-policy`, invoke the same browser with the same `--user-data-dir` and that switch to refresh an already-running instance. Installation is asynchronous either way. If login, a redirect or an unreachable site prevents a normal install, Chromium can record a placeholder. Verify the app itself before relying on its ID. [User data directory docs][userdata] · [Wayland command][ozone] · [CLI policy refresh][refresh-policy] · [Policy synchronization][sync] · [Placeholder handling][placeholder]

3. In the target profile, confirm the managed value in `chrome://policy` and the profile path in `chrome://version`, then inspect **InstalledWebApps** in `chrome://web-app-internals`. Check the expected `manifest_id` and `start_url`, not just the app name; check that its policy source is not marked as a placeholder. Copy Chromium's `!app_id` for launching (the opaque app ID is different from the manifest ID URL). Some versions expose `--list-apps=/absolute/path.json --profile-base-name=Default` for IDs and names. It is feature-gated (`--enable-features=ListWebAppsSwitch` at browser startup where available) and does not by itself rule out placeholders. [Policy page][policy-page] · [Profile path][userdata] · [App diagnostics][internals] · [App ID field][app-debug-id] · [Manifest field][app-debug-manifest] · [Placeholder field][app-debug-placeholder] · [List command][list-apps] · [List command tests][list-apps-tests]

   For subsequent kiosk launches, reuse the exact same profile:

   ```sh
   /usr/bin/chromium --ozone-platform=wayland --no-first-run \
     --user-data-dir=/var/lib/oktomusic-kiosk/chromium \
     --profile-directory=Default --app-id=REPLACE_WITH_CHROMIUM_APP_ID
   ```

   `--app-id` launches a registered app. By contrast, `--app=https://music.example.org/` works even without installation. Current upstream can route that URL into a matching already-installed app, but falls back to a standalone browser window when none matches. Neither switch installs a PWA. [App ID startup][app-id] · [URL app mode startup][app-mode]

## Using an unpacked or custom Chromium build

- **An unpacked browser is not a portable profile.** Replace `/usr/bin/chromium` with the absolute path to the standalone build's launcher (for example `/opt/oktomusic/chromium/chrome`). Keep its resources, helper binaries, target-compatible shared libraries and functional sandbox. Upstream unbranded Chromium defaults to `~/.config/chromium` regardless of where its binary is unpacked; set an explicit, persistent `--user-data-dir` to avoid colliding with the system browser and keep the data outside versioned release directories. Manage browser updates separately for unpacked Chromium snapshots. [Linux build docs][linux-build] · [Chromium user-data defaults][userdata] · [Alpine package layout and runtime dependencies][alpine] · [Chromium downloads][downloads]
- **Policy still comes from the machine.** Unpacking an unbranded upstream build under `/opt` does not relocate `/etc/chromium/policies/managed/` or isolate it from a distro Chromium reading the same policy. Chromium's desktop build does not use the test/Android `--policy` command-line policy provider. [Compiled paths][policy-path] · [Linux policy provider][policy-provider] · [Command-line policy provider][no-cli-policy]
- **Keep the launch path stable if you use desktop entries.** Chromium's Linux launcher generator uses `CHROME_WRAPPER` when set, otherwise the running executable path. The generated PWA launch arguments include the app ID, the profile basename, and an explicit, existing `--user-data-dir` used for installation. The Alpine package supplies a wrapper and XDG utilities; a custom build need not supply either. If you request OS integration, check the generated `Exec=` and actual shortcut on the target. For a Cage kiosk, invoking the app directly avoids depending on a desktop menu. [Linux shortcut executable][shortcut-exe] · [Shortcut arguments][shortcut-args] · [Shortcut profile args][shortcut-profile] · [Alpine wrapper][alpine-wrapper]
- **Check the Alpine release and architecture.** This collection targets Alpine 3.25 on `x86_64` and `x86`, but Alpine 3.25's Chromium APKBUILD only declares `aarch64 x86_64`. A standalone browser does not fix that: obtain and test a compatible full build separately for any required `x86` target. Google Chrome for Testing's official Linux download is `linux64`, and its archived binary documents Debian system dependencies; do not assume it runs on Alpine's musl system. Prefer Alpine's native package on `x86_64` unless there is a specific reason to ship a separate build. [Collection README](../README.md) · [Alpine 3.25 APKBUILD][alpine] · [Chrome for Testing platforms and dependencies][cft]
- **Provisioning without a compositor is a separate test.** Full Chromium's modern `--headless` shares desktop browser code; standalone `chrome-headless-shell` is a different product. Do not assume a headless run is equivalent to creating a working launcher and opening it inside Cage. Test the final provisioning and launch in the actual kiosk session. [Chromium headless implementation][headless] · [Linux shortcut implementation][xdg-shortcut]

## Non-policy install with the DevTools Protocol

Use this when the machine policy directory is unavailable or the install should be user-removable. The **experimental** `PWA` domain varies with the browser build; it is not a stable installer CLI. Start the exact full browser with the persistent target profile and a temporary local CDP transport. Current desktop Chromium documents `--enable-devtools-pwa-handler` for remote sessions; use it explicitly. Prefer `--remote-debugging-pipe` if the client supports it, or use the loopback-only browser endpoint during provisioning. Since Chrome 136, regular Google Chrome requires a non-default `--user-data-dir` for these switches; Chrome for Testing is exempt. Do not leave remote debugging on in the regular kiosk launcher. [PWA protocol][cdp] · [Handler switch][cdp-switch] · [Handler registration][cdp-gate] · [Debugging server bind][cdp-bind] · [Chrome 136 change][cdp-profile] · [Debugging transports][cdp-transport]

For example, add `--enable-devtools-pwa-handler --remote-debugging-port=9222` to the profile startup command. Read `webSocketDebuggerUrl` from `http://127.0.0.1:9222/json/version` and send this with a CDP WebSocket client:

```json
{
  "id": 1,
  "method": "PWA.install",
  "params": {
    "manifestId": "https://music.example.org/oktomusic",
    "installUrlOrBundleUrl": "https://music.example.org/"
  }
}
```

Use the **resolved manifest ID** (the manifest `id` resolved against the origin, or the effective `start_url` if absent). The page URL can be different. The handler loads the ordinary web install URL over HTTP(S), checks the fetched identity and returns success/error without clicking the install dialog. Supplying the URL allows a browser-level command; omitting it requires a page target with the app loaded. Browser-level commands fall back to the last-used profile, so use a dedicated user-data directory with a single profile. After success, check `PWA.getOsAppState` or the profile registry, and optionally `PWA.launch` to test the app; the state method reports badges/file handlers, not whether a `.desktop` file works. Quit the provisioning instance and restart without the debugging switches. [Browser endpoint][cdp-endpoint] · [Manifest identity standard][manifest-id] · [Handler profile selection][cdp-profile-selection] · [URL installation][cdp-install-url] · [Install result][cdp-install-result] · [PWA protocol][cdp]

There is no documented, general-purpose `chromium --install-pwa=URL` for normal PWAs. The similarly named `--install-chrome-app` is a legacy Web Store app flow; the `--install-isolated-web-app-from-*` switches are for developer-mode **Isolated Web Apps**, not a normal hosted PWA or a standalone browser archive. `--preinstalled-web-apps-dir` is a separate default-app config mechanism: current non-ChromeOS code requires packaged offline app information and disables OS integration, so it is not an equivalent replacement for the policy or CDP URL flows. [Chromium switch definitions][install-switches] · [Legacy Web Store installer][legacy-install] · [Preinstall config path][preinstall-dir] · [Non-ChromeOS preinstall restrictions][preinstall-limits]

The above was checked against upstream source and Alpine packaging, not runtime-tested against a particular standalone build or Oktomusic manifest. The test that matters for this role is a fresh kiosk profile on the chosen Alpine image: confirm policy ingestion, confirm a non-placeholder install, then restart into the installed app under Cage.

[policy]: https://github.com/chromium/chromium/blob/main/components/policy/resources/templates/policy_definitions/Miscellaneous/WebAppInstallForceList.yaml#L1-L73
[policy-path]: https://github.com/chromium/chromium/blob/main/components/policy/core/common/policy_paths.cc#L12-L23
[policy-provider]: https://github.com/chromium/chromium/blob/main/chrome/browser/policy/chrome_browser_policy_connector.cc#L403-L429
[policy-loader]: https://github.com/chromium/chromium/blob/main/components/policy/core/common/config_dir_policy_loader.cc#L38-L42
[policy-options]: https://github.com/chromium/chromium/blob/main/chrome/browser/web_applications/policy/web_app_policy_manager.cc#L643-L679
[no-cli-policy]: https://github.com/chromium/chromium/blob/main/components/policy/core/common/command_line_policy_provider.cc#L21-L40
[refresh-policy]: https://github.com/chromium/chromium/blob/main/chrome/browser/ui/startup/startup_browser_creator.cc#L1669-L1676
[sync]: https://github.com/chromium/chromium/blob/main/chrome/browser/web_applications/policy/web_app_policy_manager.cc#L451-L508
[placeholder]: https://github.com/chromium/chromium/blob/main/chrome/browser/web_applications/commands/external_app_resolution_command.cc#L184-L277
[policy-page]: https://support.google.com/chrome/a/answer/9027408
[userdata]: https://github.com/chromium/chromium/blob/main/docs/user_data_dir.md
[ozone]: https://github.com/chromium/chromium/blob/main/docs/ozone_overview.md#L185-L194
[internals]: https://github.com/chromium/chromium/blob/main/chrome/browser/ui/webui/web_app_internals/web_app_internals_handler.cc#L281-L289
[app-debug-id]: https://github.com/chromium/chromium/blob/main/chrome/browser/web_applications/web_app.cc#L1142-L1153
[app-debug-manifest]: https://github.com/chromium/chromium/blob/main/chrome/browser/web_applications/web_app.cc#L1252-L1256
[app-debug-placeholder]: https://github.com/chromium/chromium/blob/main/chrome/browser/web_applications/model/management_data.cc#L364-L382
[list-apps]: https://github.com/chromium/chromium/blob/main/chrome/browser/ui/startup/startup_browser_creator.cc#L1238-L1251
[list-apps-tests]: https://github.com/chromium/chromium/blob/main/chrome/browser/ui/startup/startup_browser_creator_browsertest.cc#L2390-L2460
[app-mode]: https://github.com/chromium/chromium/blob/main/chrome/browser/ui/startup/startup_browser_creator.cc#L408-L470
[app-id]: https://github.com/chromium/chromium/blob/main/chrome/browser/ui/startup/web_app_startup_utils.cc#L108-L132
[linux-build]: https://github.com/chromium/chromium/blob/main/docs/linux/build_instructions.md
[downloads]: https://www.chromium.org/getting-involved/download-chromium/
[shortcut-exe]: https://github.com/chromium/chromium/blob/main/chrome/browser/shell_integration_linux.cc#L598-L615
[shortcut-args]: https://github.com/chromium/chromium/blob/main/chrome/browser/shell_integration.cc#L152-L175
[shortcut-profile]: https://github.com/chromium/chromium/blob/main/chrome/browser/shell_integration.cc#L207-L234
[alpine]: https://gitlab.alpinelinux.org/alpine/aports/-/blob/3.25-stable/community/chromium/APKBUILD
[alpine-wrapper]: https://gitlab.alpinelinux.org/alpine/aports/-/blob/3.25-stable/community/chromium/chromium-launcher.sh
[cft]: https://github.com/GoogleChromeLabs/chrome-for-testing/blob/main/README.md
[headless]: https://developer.chrome.com/docs/chromium/headless
[xdg-shortcut]: https://github.com/chromium/chromium/blob/main/chrome/browser/web_applications/os_integration/web_app_shortcut_linux.cc#L1284-L1327
[cdp]: https://chromedevtools.github.io/devtools-protocol/tot/PWA/
[cdp-switch]: https://github.com/chromium/chromium/blob/main/chrome/common/chrome_switches.h#L324-L327
[cdp-gate]: https://github.com/chromium/chromium/blob/main/chrome/browser/devtools/chrome_devtools_session.cc#L130-L149
[cdp-bind]: https://github.com/chromium/chromium/blob/main/chrome/browser/devtools/remote_debugging_server.cc#L69-L95
[cdp-profile]: https://developer.chrome.com/blog/remote-debugging-port
[cdp-transport]: https://github.com/chromium/chromium/blob/main/chrome/browser/devtools/remote_debugging_server.cc#L337-L395
[cdp-endpoint]: https://github.com/chromium/chromium/blob/main/content/browser/devtools/devtools_http_handler.cc#L654-L679
[manifest-id]: https://www.w3.org/TR/appmanifest/#id-member
[cdp-profile-selection]: https://github.com/chromium/chromium/blob/main/chrome/browser/devtools/protocol/pwa_handler.cc#L167-L192
[cdp-install-url]: https://github.com/chromium/chromium/blob/main/chrome/browser/devtools/protocol/pwa_handler.cc#L244-L356
[cdp-install-result]: https://github.com/chromium/chromium/blob/main/chrome/browser/devtools/protocol/pwa_handler.cc#L420-L475
[install-switches]: https://github.com/chromium/chromium/blob/main/chrome/common/chrome_switches.h#L478-L489
[legacy-install]: https://github.com/chromium/chromium/blob/main/chrome/browser/apps/platform_apps/install_chrome_app.cc#L60-L109
[preinstall-dir]: https://github.com/chromium/chromium/blob/main/chrome/browser/web_applications/preinstalled_web_app_config_utils.cc#L57-L67
[preinstall-limits]: https://github.com/chromium/chromium/blob/main/chrome/browser/web_applications/preinstalled_web_app_manager.cc#L930-L960
