import argparse
import base64
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Prepare protected Azure deployment parameters.")
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    directory = args.directory
    parameters = {
        "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
        "contentVersion": "1.0.0.0",
        "parameters": {
            "location": {"value": "eastus2"},
            "rootCertificateData": {
                "value": base64.b64encode((directory / "vpn-root.cer").read_bytes()).decode("ascii")
            },
        },
    }
    output = directory / "deployment.parameters.json"
    with output.open("x", encoding="utf-8") as file:
        json.dump(parameters, file, indent=2)
    print("Protected deployment parameters created; secret values were not logged.")


if __name__ == "__main__":
    main()
