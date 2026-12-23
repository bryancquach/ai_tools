import argparse

from minipkg.service import Service


def main():
    argparse.ArgumentParser().parse_args()
    return Service().run()


if __name__ == "__main__":
    main()
