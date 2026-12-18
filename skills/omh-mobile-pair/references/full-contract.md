# Mobile Pair

Load this on-demand contract after the compact `mobile-pair` body identifies the
workflow. The main body already holds `Why This Exists`, `First Steps`,
`Quality bar`, `Handoff policy`, `Safety rules`, `Completion Checklist`,
`Recovery Notes`, and the runtime rail; this file holds only the examples,
sibling routing boundaries, and expanded input/output/artifact lists.

## Do Not Use When

- The user is releasing an iOS or Android app through a store; use `omh-mobile-release`.
- The user wants the omh-mobile app's own code changed or debugged rather than this computer paired.
- The user wants a Bluetooth device, a car, or another app's account connected to a phone.

## Examples

Good example:

- Prompt: pair my phone: omh mobile pair 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAVq omh-mobile'
- Expected behavior: Confirm interactive access, then run `omh mobile pair --allow-interactive --json` with the public key. Report status, host, port, user and the ed25519 fingerprint, and hand Remote Login to the person if `remote_login_on` is not true.
- Why: The key identifies the phone. Only the person can authorize terminal access.

Bad example:

- Prompt: pair my phone with the car over bluetooth
- Expected behavior: Decline the pairing workflow; this is not the omh-mobile app.
- Why: Bluetooth pairing is a phone setting, not an SSH key for the omh-mobile app.

## Full Input, Output, and Artifact Expectations

Required inputs:

- the public key line the app shows (`ssh-ed25519 ...`), pasted by the person

Expected outputs:

- the pair status read from `omh_mobile_pair/v1`
- host, port, user and host key fingerprint to enter in the app
- the person's remaining steps

Artifact expectations:

- one tagged key line with the OMH SSH dispatcher in the account's SSH login keys
