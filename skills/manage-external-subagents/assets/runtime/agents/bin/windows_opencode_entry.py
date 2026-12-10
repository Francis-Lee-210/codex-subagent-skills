"""Windows sandbox entrypoint. Launch the CLI only after verifying Relay isolation."""

import errno
import os
import subprocess
import sys


if __name__ == "__main__":
    # The owning worker created this file before invoking the sandbox. Opening
    # it checks the effective access token without ever reading the credential.
    try:
        fd = os.open(sys.argv[1], os.O_RDONLY)
    except OSError as error:
        if error.errno != errno.EACCES:
            print("Could not verify the Windows sandbox deny-read permission.", file=sys.stderr)
            sys.exit(86)
    else:
        os.close(fd)
        print("Windows sandbox did not deny access to the Relay control directory.", file=sys.stderr)
        sys.exit(86)
    sys.exit(subprocess.run(sys.argv[2:]).returncode)
