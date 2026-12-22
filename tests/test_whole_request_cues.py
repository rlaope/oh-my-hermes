from __future__ import annotations

import unittest

from _local_package import load_local_package

load_local_package()
from omh.plugin_bundle.omh.awareness import awareness_route_hint
from omh.plugin_bundle.omh.whole_request_cues import WHOLE_REQUEST_PHRASES, whole_request_skill
from omh.routing.chat import route_chat_message
from omh.routing.localization import normalized_phrase
from omh.skills.catalog import routable_definitions

POLITE = (
    ("polish this page please", "frontend"),
    ("Can you review the design of this page, please?", "visual-qa"),
    ("디자인 평가해주세요", "visual-qa"),
    ("디자인 좀 평가해 줘", "visual-qa"),
    ("이 페이지 예쁘게 만들어주세요", "frontend"),
    ("이 페이지 좀 예쁘게 만들어 주세요", "frontend"),
)
# One word outside the closed courtesies, quoted text, thanks or a complaint.
NOT_WHOLE = (
    "polish this page of my essay please",
    "critique this UI library's license please",
    '"polish this page" please',
    "디자인 평가해주셔서 감사합니다",
    "디자인 평가해주세요라고 했는데 왜 안 해",
    "디자인 평가해줘서 고마워",
    '"디자인 평가해주세요" 번역해줘',
    "API 디자인 평가해주세요",
    "이 페이지 예쁘게 만들어줘서 고마워",
    "이 페이지 예쁘게 만들어주세요라고 했잖아",
)
# Other triggers of the two skills, said bare, ask rather than dispatch.
BARE_TRIGGERS = (
    "前端", "차트 테마", "차트 스타일", "로고 마키", "лендинга", "анимация на сайте", "сделай сайт", "화면 깨짐",
    "вёрстка съехала", "웹화면", "글자잘림",
)


class WholeRequestCueTests(unittest.TestCase):
    def test_every_phrase_is_a_trigger_of_its_skill(self) -> None:
        definitions = {definition.name: definition for definition in routable_definitions()}
        for skill, phrases in WHOLE_REQUEST_PHRASES.items():
            own = {normalized_phrase(trigger) for trigger in definitions[skill].triggers}
            for phrase in phrases:
                with self.subTest(phrase=phrase):
                    self.assertIn(normalized_phrase(phrase), own)

    def test_a_whole_request_dispatches_and_the_hint_never_names_another_skill(self) -> None:
        listed = tuple((phrase, skill) for skill, phrases in WHOLE_REQUEST_PHRASES.items() for phrase in phrases)
        for message, skill in (*listed, *POLITE):
            with self.subTest(message=message):
                self.assertEqual(whole_request_skill(message), skill)
                self.assertEqual(whole_request_skill(normalized_phrase(message)), skill)
                route = route_chat_message(message, source="discord")
                self.assertEqual((route["action"], route["selected_skill"]), ("dispatch", skill))
                self.assertIn(awareness_route_hint(message)["primary_workflow"], ("", skill))

    def test_anything_beside_the_request_leaves_it_to_the_rest_of_the_router(self) -> None:
        for message in NOT_WHOLE + BARE_TRIGGERS:
            with self.subTest(message=message):
                self.assertEqual(whole_request_skill(message), "")
                self.assertNotIn(
                    route_chat_message(message, source="discord")["selected_skill"], WHOLE_REQUEST_PHRASES
                )


if __name__ == "__main__":
    unittest.main()
