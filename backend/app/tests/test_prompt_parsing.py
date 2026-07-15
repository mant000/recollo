from app.modules.prompts.parsing import parse_model_object


def test_parse_model_object_accepts_json_like_field_blocks() -> None:
    payload = parse_model_object(
        """
{
 summary:"心理测评报告",
 facts:[
   { claim:"负性事件得分为3", chunk_id:"chunk-1" }
 ],
 confidence:0.82
}
"""
    )

    assert payload["summary"] == "心理测评报告"
    assert payload["facts"][0]["chunk_id"] == "chunk-1"
    assert payload["confidence"] == 0.82


def test_parse_model_object_accepts_colon_field_blocks() -> None:
    payload = parse_model_object(
        """
question_meaning: 比较肖伟鹏的负性事件水平
reasoning_type: ranking
keywords: ["肖伟鹏", "负性事件", "排名"]
"""
    )

    assert payload["question_meaning"] == "比较肖伟鹏的负性事件水平"
    assert payload["keywords"] == ["肖伟鹏", "负性事件", "排名"]
