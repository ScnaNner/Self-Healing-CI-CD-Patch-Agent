package healing

import rego.v1

default allow := false

allow if {
	regex.match("^(src|app)/([A-Za-z_][A-Za-z_0-9]*/)*[A-Za-z_][A-Za-z_0-9]*[.]py$", input.path)
	not regex.match("(^|/)(tests?|test[.]py|test_[^/]*|[^/]*_test[.]py|conftest[.]py)($|/)", lower(input.path))
	input.lines >= 1
	input.lines <= 40
	input.confidence >= 0.75
	input.confidence <= 1
	input.skip == false
	input.removed == false
}
