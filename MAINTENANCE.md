# Maintaining Embercade

I missed RetroBat when I moved to Linux. I wanted to pick up a controller, play a game and come back to my library without leaving my regular desktop. I use Embercade for my own collection, and I intend to maintain it for the long term.

A working setup and the saves that go with it matter more to me than a new feature. I release changes when there is a reason to do so. During quiet periods, I want you to be able to see what I last checked and where to report a problem.

## Project health

| Area | Status on 23 December 2026 |
| --- | --- |
| Maintainer | [RetroGamerGER](https://github.com/RetroGamerGER) · Active development and maintenance |
| Release | [Embercade 1.0.12](https://github.com/RetroGamerGER/Embercade/releases/tag/v1.0.12) · 22 December 2026 |
| Installation scope | [x86-64, Arch-based Linux with Pacman and host Python 3.14](https://github.com/RetroGamerGER/Embercade/blob/main/docs/GETTING_STARTED.md). [Other distributions](https://github.com/RetroGamerGER/Embercade/blob/main/ROADMAP.md) are planned for testing. |
| Hardware example | [10 December 2026](https://github.com/RetroGamerGER/Embercade/issues/1#issuecomment-7593212562) · I checked rendering on an RTX 4080 Laptop GPU and an RX 9070 XT for the fix released in 1.0.2. This result covers that build. |
| Security review | No separate security review date is recorded here for 1.0.12. |

For each new check I record the date, build, environment, result, known limits and a link to the evidence. I keep older results tied to their original versions.

## Who makes decisions

I use ChatGPT and Codex extensively to develop Embercade. Dot helps me follow issues and pull requests. Astra and Codex help reproduce bugs, write patches and run tests. I set priorities, review changes, test on my hardware and decide what to merge, sign and publish.

## Reporting problems

[Open an issue](https://github.com/RetroGamerGER/Embercade/issues) with your Embercade version, distribution, graphics card, desktop or Gamescope session, emulator or core, and the shortest steps that reproduce the problem. Include the last working version if you know it. Please leave out games, BIOS files, account tokens, personal API keys and private paths.

If a report concerns a vulnerability, use private reporting when available. Otherwise, request a private contact without posting sensitive details. I prioritize risks to saves, credentials and update integrity. I identify the affected builds, document a safe recovery path and publish the fix and its limits when ready.

## Maintenance schedule

These are my review targets. Response times depend on the issue and the hardware available.

- **Weekly** — Review reports, pull requests and security notices for bundled dependencies and upstream projects.
- **Monthly and after major system changes** — Check first launch, controller navigation, graphics and return from a game. Record which desktops and GPUs I used.
- **Quarterly** — Rebuild from the [published sources](https://github.com/RetroGamerGER/Embercade/blob/main/docs/SOURCE_ACCESS.md) and check that another contributor can follow the instructions without a private chat history.

## Before a release

- [ ] Reproduce the original problem and run the relevant regression tests on the packaged AppImage.
- [ ] Use a disposable profile for installation and migration tests. Check that existing settings and saves survive. For backup changes, restore a test save and load it in a game.
- [ ] For core updates, interrupt a batch, restore the previous core and confirm it launches. Keep [Embercade signature checks](https://github.com/RetroGamerGER/Embercade/blob/main/docs/SOFTWARE_UPDATES.md) separate from checks on third-party downloads.
- [ ] Match the package to its sources, [component licenses](https://github.com/RetroGamerGER/Embercade/blob/main/LICENSE), [third-party notices](https://github.com/RetroGamerGER/Embercade/blob/main/THIRD_PARTY_NOTICES.md), manifests and signed checksums.
- [ ] Publish the test scope, known issues and recovery instructions. Link the release from the original reports.

If I need to pause maintenance, I will update the README with the last tested release, known risks and a contact route. Build instructions, test evidence and recovery notes stay in the repository so another maintainer can pick up the work.

## Community credits

The personal thank-you in the [README](https://github.com/RetroGamerGER/Embercade/blob/main/README.md) is part of Embercade. For every README edit, compare **A special thank you to the community ❤️** with the previous version, from its heading through the closing message. Keep the text, names, links and artwork credits intact. That includes the personal thanks to Batocera, RetroBat, EmulationStation, Libretro, RetroArch, ScreenScraper, RetroAchievements, Duimon, the other bezel artists, theme creators, emulator developers and community contributors. Keep watermarks and individual notices with the artwork. Add new credits with care and welcome corrections from creators.
