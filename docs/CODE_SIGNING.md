# Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by
[SignPath Foundation](https://signpath.org).

> **Not in force yet.** Releases up to v2.5.58 carry no signature: the steps under *Turning signing on* are still
> to be done. This page is the policy the signed builds will follow.

ELI v2 is open source (GNU AGPL 3.0). Its Windows builds are to be signed so that Windows' Smart App Control, which
runs a program it does not already know only when it is code-signed, lets ELI run.

## What gets signed

Every file is built from this repository's own source by its GitHub Actions workflows, on GitHub-hosted
runners, and signed there; nothing built elsewhere is signed.

| What | Workflow | SignPath artifact configuration |
|---|---|---|
| Every program file of the Windows app (`ELI.exe`, `ELI-Server.exe`, and each `.dll` and `.pyd` it carries) | `.github/workflows/release.yml`, job `build-windows` | `windows-bundle` (`packaging/windows/signpath/windows-bundle.xml`) |
| The Windows installer, `ELI-Setup-<version>.exe` | the same job, after the installer is built from the signed app | `windows-installer` (`packaging/windows/signpath/windows-installer.xml`) |
| The libraries of the Windows GPU packs (`cuda-*.whl`, `vulkan-*.whl` in the `gpu-packs` pre-release) | `.github/workflows/gpu-packs.yml` | `gpu-pack` (`packaging/windows/signpath/gpu-pack.xml`) |

The portable zip is made from the signed app. macOS and Linux builds are not signed by this programme.

## Team roles

- Committers and reviewers: [ShadowESC95](https://github.com/ShadowESC95)
- Approvers: [ShadowESC95](https://github.com/ShadowESC95)

Every signing request is approved by an approver before it is signed. Everyone with these roles uses
multi-factor authentication on GitHub and on SignPath.

## Privacy

This program will not transfer any information to other networked systems unless specifically requested by
the user or the person installing or operating it. ELI v2 runs offline by default; a download (a model, a
GPU pack) happens only when the person using it asks for one.

## Turning signing on (the owner's steps)

Until these are done, the release and pack workflows skip every signing step and build unsigned, as before.

1. Apply at [signpath.org](https://signpath.org) for the open-source programme, naming this repository.
   Turn on multi-factor authentication for GitHub and for SignPath.
2. In SignPath, once accepted: the project, its release signing policy, and three artifact configurations
   named `windows-bundle`, `windows-installer` and `gpu-pack`, each pasted from the file the table names
   (SignPath checks each one when it is saved). Install the SignPath GitHub App on the repository, or keep
   the workflows' `actions: read` permission.
3. In this repository's settings: the secret `SIGNPATH_API_TOKEN` (a SignPath API token with submitter
   rights) and the variables `SIGNPATH_ORGANIZATION_ID`, `SIGNPATH_PROJECT_SLUG` and
   `SIGNPATH_SIGNING_POLICY_SLUG`.
4. The GPU packs already published were built before signing: delete the Windows packs from the `gpu-packs`
   pre-release and run `gpu-packs.yml` again, so ELI installs signed ones.
5. Tag a release as usual; each signing request waits for an approver's approval in SignPath.
