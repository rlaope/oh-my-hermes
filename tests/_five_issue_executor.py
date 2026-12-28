"""Handle cheap protocol probes before loading the process harness."""


def executor_main(executor: str, argv: list[str]) -> int:
    """Native-shaped argv adapter used only by local public-dispatch scenarios."""
    if '--version' in argv:
        print('five-issue-process-fixture 1.0')
        return 0
    if '--help' in argv:
        if '--fixture-unsupported-help' in argv:
            print('exec')
            return 0
        print('exec --json resume' if executor == 'codex' else
              '--output-format stream-json --verbose --resume')
        return 0
    if 'resume' in argv or any(arg.startswith('--resume') for arg in argv):
        raise AssertionError('fixture_resume_must_never_launch')

    from five_issue_process_fixture import dispatch_executor

    return dispatch_executor(executor, argv)
