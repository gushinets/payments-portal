<!--
Required PR title format: DEV-<number> - <summary> or ANY-<number> - <summary>
Example: DEV-1043 - Align Portal documentation and PR validation
Pattern: ^(?:DEV|ANY)-[1-9][0-9]* - \S.*$
-->

## Linear issue

<!-- Replace the placeholder with one real Linear URL on its own line.
Use URL, <URL> or [label](URL). Match the title's prefix and number. -->

https://linear.app/paveldik/issue/DEV-000/replace-with-real-issue

## Outcome and acceptance criteria

- [ ] Describe the user or operational outcome.
- [ ] List the acceptance criteria satisfied by this PR.

## Risk class

<!-- Select one and explain high-risk changes. -->

- [ ] Low — docs, tests, or isolated reversible maintenance
- [ ] Medium — application behavior with bounded impact
- [ ] High — payment, auth, legal, personal data, migration, secrets, or production

## Baseline or reproduction evidence

<!-- Show the previous failure, state, or measurable baseline. -->

## Verification evidence

```text
Commands and results
```

<!-- Attach browser screenshots/traces and runtime queries when relevant. -->

## Documentation and migration impact

- Documentation updated or not applicable:
- Migration impact or not applicable:

## Peer impact

<!-- For integration changes, record the peer SHA inspected, affected contract/map,
and linked peer issue/PR. For an internal change, write None and explain why
the peer is unaffected.

For a joint run, record both tested SHAs, the scenario or command, the result,
and the evidence link. Mark a pair awaiting verification as Pending and list
its intended SHAs and scenario. -->

Run joint verification when the change affects behavior the peer relies on.
Use the [joint runtime verification guide](https://github.com/gushinets/payments-portal/blob/main/docs/integrations/platform-kernel.md#joint-runtime-verification)
to choose the pair and scenario.

## Remaining debt

<!-- Link follow-up Linear tickets; write "None" when there is no known debt. -->
