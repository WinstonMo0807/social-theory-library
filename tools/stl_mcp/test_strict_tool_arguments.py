import unittest

from pydantic import BaseModel, Field, ValidationError

from strict_tool_arguments import DuplicateJSONKeyError, StrictFuncMetadata, strict_json_loads


class Arguments(BaseModel):
    operations: list[dict] = Field(min_length=1)
    requirements: list[dict] = Field(min_length=1)


class StrictToolArgumentTests(unittest.TestCase):
    def test_json_decoder_rejects_duplicate_and_nonfinite_values(self):
        self.assertEqual(strict_json_loads(b'{"a": 1}'), {"a": 1})
        with self.assertRaises(DuplicateJSONKeyError):
            strict_json_loads(b'{"a": 1, "a": 2}')
        with self.assertRaises(ValueError):
            strict_json_loads(b'{"a": NaN}')

    def test_metadata_rejects_string_encoded_nested_values(self):
        metadata = StrictFuncMetadata.model_construct(
            arg_model=Arguments, output_schema=None, output_model=None, wrap_output=False)
        with self.assertRaises(ValidationError):
            metadata.pre_parse_json({"operations": "[{\"key\":\"x\"}]", "requirements": []})
        valid = {"operations": [{"key": "x"}], "requirements": [{"section": "summary"}]}
        self.assertEqual(metadata.pre_parse_json(valid), valid)


if __name__ == '__main__':
    unittest.main()
