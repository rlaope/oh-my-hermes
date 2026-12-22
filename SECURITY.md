# Security Policy

## Supported Versions

The project is early. Security fixes target the latest `main` branch until
versioned releases are established.

## Reporting a Vulnerability

Report privately through GitHub:
[Report a vulnerability](https://github.com/rlaope/oh-my-hermes/security/advisories/new).
Only the maintainers and the people you add can read the report, and the
discussion stays there until a fix is out. The form needs a GitHub account and
is also under the repository's **Security** tab.

Do not put details in a public issue, pull request or chat. If the form does
not open for you, open an issue that only asks for private contact, without
details.

Please include:

- affected command or file
- reproduction steps
- expected impact
- whether credentials, local files, or Hermes config can be affected

## Security Boundaries

`omh` is a local installer. It should not silently patch Hermes internals,
overwrite unmanaged files, or execute network actions during normal install,
apply, list, doctor, snippet, or uninstall commands.

