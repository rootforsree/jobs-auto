#!/usr/bin/env python3
"""Generic board adapter contract for jobs-auto: any board, one shape.

Every adapter, existing (greenhouse, lever, ashby, workable,
smartrecruiters) and new (recruitee, personio, generic HTML), exposes:

  fetch_listings(board)          -> list[Job]
  fetch_form(job_or_url)         -> Form
  map_fields(form, profile, packet=None) -> MappedFields
  submit_guarded(packet, ...)    -> Result   (dry-run unless consent
                                              recorded AND caller opts in)

Job dict minimum: source, company, job_id, title, location, url,
apply_url, description_plain. Extra keys allowed.
Form dict minimum: fields (list of {name,label,type,required,options}),
captcha (None or kind), action_url, method.
Result dict minimum: status in {dry_run, submitted, blocked_captcha,
validation_error, needs_human}, detail.

Refactor note: existing adapters already return these shapes under
slightly different names (fetch_form_structure, map_profile, submit).
ADAPTERS below wraps them without touching their internals, so engine,
intake, and run_daily call one interface. New adapters implement the
contract directly. Real submission stays browser-step for captcha
boards; submit_guarded never bypasses a captcha and never sends when
profile auto_submit is false or consent date is missing.
"""
import importlib

CONTRACT = ("fetch_listings", "fetch_form", "map_fields", "submit_guarded")

# module -> (listings fn, form fn, map fn, submit fn)
_WRAPPERS = {
    "greenhouse": ("fetch_listings", "fetch_form", "map_fields", "submit"),
    "lever": ("fetch_listings", "fetch_form_structure", "map_profile", "submit"),
    "ashby": ("fetch_listings", "fetch_form_structure", "map_profile", "submit"),
    "workable": ("fetch_listings", "fetch_form_structure", "map_profile", "submit"),
    "smartrecruiters": ("fetch_listings", "fetch_form_structure",
                        "map_profile", "submit"),
    "extra_boards": ("fetch_listings", "fetch_form", "map_fields",
                     "submit_guarded"),
    "generic": ("fetch_listings", "fetch_form", "map_fields",
                "submit_guarded"),
}


class Adapter:
    def __init__(self, name):
        self.name = name
        self.mod = importlib.import_module(name)
        names = _WRAPPERS[name]
        self._fns = dict(zip(CONTRACT, names))

    def _fn(self, contract_name):
        fn = getattr(self.mod, self._fns[contract_name], None)
        if fn is None:
            raise NotImplementedError(
                f"{self.name} has no {self._fns[contract_name]}")
        return fn

    def fetch_listings(self, board, **kw):
        return self._fn("fetch_listings")(board, **kw)

    def fetch_form(self, job_or_url, **kw):
        return self._fn("fetch_form")(job_or_url, **kw)

    def map_fields(self, form, profile, packet=None, **kw):
        fn = self._fn("map_fields")
        try:
            return fn(form, profile, packet, **kw)
        except TypeError:
            return fn(profile, packet or {}, form, **kw)

    def submit_guarded(self, packet, profile=None, really=False, **kw):
        if really and not consent_ok(profile or packet.get("profile", {})):
            return {"status": "needs_human",
                    "detail": "consent gate: auto_submit/consent date missing"}
        fn = self._fn("submit_guarded")
        try:
            return fn(packet, really=really, **kw)
        except TypeError:
            return fn(packet, **kw)


def consent_ok(profile):
    return bool(profile.get("auto_submit")
                and profile.get("consent_recorded_date"))


def get_adapter(name):
    return Adapter(name)


def available():
    out = {}
    for name in _WRAPPERS:
        try:
            importlib.import_module(name)
            out[name] = True
        except Exception as e:
            out[name] = f"unavailable: {e}"
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(available(), indent=2))
