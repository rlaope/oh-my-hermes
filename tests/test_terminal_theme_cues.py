"""The words that keep `terminal-theme` and its plugin hint out of messages about something else."""
from __future__ import annotations

import unittest

from omh.plugin_bundle.omh.awareness import awareness_route_hint_context
from omh.plugin_bundle.omh.terminal_theme_cues import terminal_theme_korean_wish, terminal_theme_other_sense
from omh.routing.localization import normalized_phrase
from omh.skills.terminal_theme_skill import REFERENCE


class TerminalThemeCues(unittest.TestCase):
    def test_the_hint_stays_away_with_the_route(self) -> None:
        for message in ("omher theme command crashes with exit 1, please debug", "implement omher theme list pagination in rust",
                        "make my terminal look like the old one, it broke after the update", "omher theme list needs pagination",
                        "explain omher theme apply", "add pagination to the omher theme command"):
            self.assertNotIn("terminal-theme", awareness_route_hint_context(message), message)
        for message in ("make my terminal look like a forest", "undo the omher theme", "비 오는 밤 느낌으로 터미널 테마 만들어줘"):
            self.assertIn("terminal-theme", awareness_route_hint_context(message), message)

    def test_words_a_wish_may_hold_do_not_hold_it_back(self) -> None:
        for message in ("make a rust-coloured terminal theme", "a terminal theme where errors stand out",
                        "fix the colours of my terminal theme", "make my terminal look like a hello kitty room",
                        "bring my iTerm colours to omher"):
            self.assertFalse(terminal_theme_other_sense(message), message)
        self.assertTrue(terminal_theme_other_sense("bring my iTerm colours to Ghostty"))
        self.assertTrue(terminal_theme_other_sense("change the terminal theme default in config.py."))

    def test_a_thing_named_after_a_look_is_not_the_look(self) -> None:
        for message, other in (
            ("change the terminal background refresh rate", True), ("design a terminal theme quiz for kids", True),
            ("apply our terminal theme license to the package", True), ("터미널 배경 음악을 바꿔줘", True),
            ("터미널 테마 공모전 포스터를 만들어줘", True),
            ("make my terminal theme darker", False), ("make a terminal theme. keep it readable", False),
            ("create a terminal background gradient from navy to plum", False), ("change my terminal theme, it is too bright", False),
            ("create a terminal theme called winter harbour", False), ("apply the terminal theme you made yesterday", False),
            ("터미널 테마 비 오는 밤을 담아서 만들어줘", False), ("터미널 배경을 어두운 바다 사진으로 바꿔줘", False),
            # said once as itself, it is asked for whatever else is named after it
            ("make a terminal theme for the terminal theme contest", False),
        ):
            self.assertEqual(terminal_theme_other_sense(message), other, message)

    def test_an_everyday_korean_wish_gets_the_hint(self) -> None:
        for message in (
            "터미널 배경 이쁘게 해줘", "터미널 배경 그라데이션으로 바꿔줘", "터미널 배경 투명도 조정해줘", "터미널 테마 추천해줘",
            "터미널 글자색 초록으로", "터미널 반투명하게 해봐", "터미널 색깔 바꾸고 싶은데", "터미널 그라데이션 배경 가능?",
            "터미널 배경사진 빼줘", "터미널 바다 사진으로 해줘", "터미널 레트로 감성 ㄱㄱ", "터미널 꾸며줘",
            "터미널 겨울 분위기 나게 해줘 크리스마스도 지났으니까", "터미널 테마 추천해서 적용해봐", "터미널 원래대로 돌려줘",
            "터미널 뒤에 벚꽃 사진 넣어주세요", "터미널 레트로 감성으로 가자", "터미널 네온 느낌 원해", "터미널 화면이 너무 눈부셔요",
            "터미널 글자가 잘 안 보여서 대비 좀 높여줘", "터미널 노을 색 그라데이션 어때",
            "omher용 터미널 테마 만들어줘",
            "터미널 herdr처럼 꾸며줘", "터미널 글자 잘 보일 수 있게 색 바꿔줘",
            "터미널 배경을 볼 수 있게 밝게 해줘", "터미널 다크모드로 바꿔줘", "터미널 배경에 사진 추가해줘", "make the terminal background less bright",
            "make the terminal theme darker", "make my terminal theme feel like autumn",
            "오므허 앱 터미널 배경 어둡게 해줘", "make a terminal theme for the omher app",
        ):
            self.assertIn("terminal-theme", awareness_route_hint_context(message), message)

    def test_other_korean_about_a_terminal_gets_no_hint(self) -> None:
        for message in (
            "터미널 테스트 추가해줘", "터미널 색상 파싱 버그 고쳐줘", "터미널 테마 컴포넌트 리팩터링", "터미널에 로그 출력해줘",
            "터미널 배경에서 서버 돌려줘", "터미널 아까 켠 서버 돌려줘", "터미널 배경으로 빌드 돌려줘", "터미널에서 배경색 검색해줘",
            "터미널 테마 저장 API 만들어줘", "터미널 관련 README에서 테마라는 용어를 스킨으로 바꿔줘",
            "터미널 업데이트 공지에 어두운 전망은 빼고 써줘", "터미널 핸들러에 테마라는 변수명 헷갈리니까 바꿔줘",
            "터미널 명령어 발표 자료 배경은 흰색으로 만들어줘", "고속버스터미널 배경으로 소설 써줘", "공항 터미널 사진 찾아줘",
            "run this in the terminal background and make a report at night", "turn my terminal background job off",
            "고속버스 터미널 예매 페이지에 다크 테마 넣어줘", "터미널 장애에 대비해줘",
            "Zed용 터미널 테마 만들어줘",
            "대시보드 터미널 색 바꿔줘", "터미널 테마를 플러그인으로 만들어줘", "터미널 배경색을 설정에서 바꿀 수 있게 해줘",
            "우리 앱 터미널 화면 배경 어둡게 바꿔줘", "이 앱 터미널 배경 어둡게 해줘", "맥 기본 터미널 배경 어둡게 해줘",
            "터미널 다크모드 추가해줘", "change the terminal background in the app to black", "set the terminal theme from the config file",
            "우리 앱의 터미널 배경 컴포넌트 검정으로 바꿔줘", "아이폰용 터미널 배경화면 만들어줘",
            "윈도우 터미널 배경 투명하게 해줘", "터미널 배경 작업 일정을 바꿔줘", "터미널을 자연스러운 느낌으로 번역해줘",
            "iTerm 터미널 배경을 검은색으로 하는 법 알려줘", "터미널 테마 설정 화면을 앱에 만들어줘", "터미널 테마 발표 자료 만들어줘",
            "make the omher theme command faster", "change the terminal theme in our web app to dark",
        ):
            self.assertNotIn("terminal-theme", awareness_route_hint_context(message), message)

    def test_the_skill_promises_no_see_through_window(self) -> None:
        self.assertIn("window is never see-through, so say that plainly", REFERENCE)

    def test_the_skill_converts_a_picture_before_it_drops_its_profile(self) -> None:
        self.assertRegex(REFERENCE, r'`magick in -auto-orient -profile "SRGB" -strip scene\.jpg`')

    def test_a_korean_wish_needs_a_verb_and_is_read_in_the_router_s_letters_too(self) -> None:
        for message, wish in (("터미널을 비 오는 밤 느낌으로 만들어줘", True), ("이 사진을 터미널 배경으로 써줘", True),
                              ("터미널을 자연스러운 느낌으로 번역해줘", False), ("터미널 배경으로 뭐가 좋아", False)):
            for text in (message, normalized_phrase(message)):
                self.assertEqual(terminal_theme_korean_wish(text), wish, message)


if __name__ == "__main__":
    unittest.main()
