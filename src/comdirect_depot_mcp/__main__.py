import argparse

from . import credentials
from .server import create_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Local, read-only MCP server for your own comdirect depot.")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("serve", help="run the server (default, started by the MCP client)")
    commands.add_parser("configure", help="store your comdirect credentials in the keychain")
    commands.add_parser("delete", help="remove the credentials from the keychain")
    commands.add_parser("reset-login-limit", help="allow logins again after you logged in on comdirect.de")
    command = parser.parse_args().command

    if command == "configure":
        credentials.configure()
    elif command == "delete":
        credentials.delete()
    elif command == "reset-login-limit":
        credentials.STATE_FILE.unlink(missing_ok=True)
        print("Login limit reset.")
    else:
        create_server().run()


if __name__ == "__main__":
    main()
