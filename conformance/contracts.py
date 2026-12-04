"""Validate the checked-in OpenAPI schema vocabulary and wire examples locally."""
import json
from pathlib import Path
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

BASE = "https://whp.invalid/spec/"
api = json.loads(Path("spec/openapi.json").read_text())
snapshot = json.loads(Path("spec/snapshot.schema.json").read_text())
registry = Registry().with_resources([
    (BASE + "openapi.json", Resource(api, DRAFT202012)),
    (BASE + "snapshot.schema.json", Resource(snapshot, DRAFT202012)),
])


def validate(name, value):
    ref = BASE + "openapi.json#/components/schemas/" + name
    Draft202012Validator({"$ref": ref}, registry=registry).validate(value)


def main():
    Draft202012Validator.check_schema(snapshot)
    for schema in api["components"]["schemas"].values():
        Draft202012Validator.check_schema(schema)
    names = dict(create="Create", claim="Claim", renew="Renew", accept="Accept", report="Report",
                 offer="Offer", cancel="Cancel")
    for step in json.loads(Path("conformance/trace.json").read_text()):
        if step["op"] in names:
            validate(names[step["op"]], step["body"])
    proof = json.loads(Path("conformance/proof.json").read_text())
    validate("ReportStrict", proof["report"] | {"epoch": 1, "source_proof": proof["proof"]})
    print("OpenAPI component schemas, shared requests and signed request validated.")


if __name__ == "__main__":
    main()
