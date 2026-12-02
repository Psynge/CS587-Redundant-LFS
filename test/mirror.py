# Shared helper for running each test case identically against both the
# active and the backup log image, so every test exercises the mirror pair
# rather than a single log.

MIRRORS = [("a", "active_lfstest.log"), ("b", "backup_lfstest.log")]


def for_each_mirror(subtests, body):
    for label, logname in MIRRORS:
        with subtests.test(msg=label):
            body(logname)
