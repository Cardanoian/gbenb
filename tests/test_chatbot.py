from unittest import TestCase
from unittest.mock import Mock, call, patch

import faiss
from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from streamlit.testing.v1 import AppTest

import streamlit_app as app


class ChatbotTests(TestCase):
    def test_question_preprocessing(self):
        self.assertEqual(app.preprocess_question("  늘봄   신청 기간 알려 주세요 "), "늘봄 신청 기간")
        self.assertEqual(app.preprocess_question("  수당  "), "수당")

    def test_original_and_cleaned_queries_use_best_distance_per_section(self):
        first = Document(page_content="신청 기간", metadata={"source": "안내.pdf"})
        second = Document(page_content="신청 절차", metadata={"source": "안내.pdf"})
        db = Mock()
        db.similarity_search_with_score.side_effect = [
            [(second, 0.3), (first, 0.8)],
            [(first, 0.1), (second, 0.9)],
        ]

        docs = app.search_documents(db, "신청 기간 알려 주세요")

        self.assertEqual(docs, [first, second])
        self.assertEqual(
            db.similarity_search_with_score.call_args_list,
            [call("신청 기간 알려 주세요", k=5), call("신청 기간", k=5)],
        )

    def test_filtered_context_matches_sources_and_handles_gemini_blocks(self):
        near = Document(page_content="돌봄 기간은 3월입니다.", metadata={"source": "돌봄.pdf"})
        far = Document(page_content="무관한 문서", metadata={"source": "기타.pdf"})
        db = Mock()
        db.similarity_search_with_score.return_value = [(near, 0.2), (far, 1.6)]
        with patch.object(app, "ChatGoogleGenerativeAI") as model:
            model.return_value.invoke.return_value = AIMessage(
                content=[{"type": "text", "text": "3월입니다."}]
            )
            response = app.answer_question("돌봄 기간", db)

        db.similarity_search_with_score.assert_called_once_with("돌봄 기간", k=5)
        db.as_retriever.assert_not_called()
        prompt = model.return_value.invoke.call_args.args[0]
        self.assertIn(near.page_content, prompt)
        self.assertNotIn(far.page_content, prompt)
        self.assertEqual(response["output_text"], "3월입니다.")
        self.assertEqual(
            response["source_documents"],
            [{"source": "돌봄.pdf", "content": near.page_content}],
        )

    def test_no_match_skips_generation(self):
        db = Mock()
        db.similarity_search_with_score.return_value = [(Document(page_content="무관"), 1.5)]
        with patch.object(app, "ChatGoogleGenerativeAI") as model:
            response = app.answer_question("돌봄 수당", db)
        model.assert_not_called()
        self.assertEqual(response["source_documents"], [])
        self.assertIn("찾을 수 없습니다", response["output_text"])

    def test_missing_api_keys_show_configuration_message(self):
        for missing in ("OPENAI_API_KEY", "GOOGLE_API_KEY"):
            keys = {"OPENAI_API_KEY": "test", "GOOGLE_API_KEY": "test", "GEMINI_API_KEY": ""}
            keys[missing] = ""
            with self.subTest(missing=missing), patch.dict("os.environ", keys):
                test = AppTest.from_file(app.__file__, default_timeout=20).run()
                self.assertFalse(test.exception)
                self.assertIn(missing, test.error[0].value)

    def test_chat_history_keeps_sources_after_rerun(self):
        index = faiss.read_index(str(app.INDEX_DIR / "index.faiss"))
        keys = {"OPENAI_API_KEY": "test", "GOOGLE_API_KEY": "test"}
        with (
            patch.dict("os.environ", keys),
            patch.object(
                app.OpenAIEmbeddings, "embed_query", return_value=index.reconstruct(0).tolist()
            ),
            patch.object(
                app.ChatGoogleGenerativeAI, "invoke", return_value=AIMessage(content="답변")
            ),
        ):
            test = AppTest.from_file(app.__file__, default_timeout=20).run()
            self.assertFalse(test.error)
            self.assertTrue(test.sidebar.text)
            test.chat_input[0].set_value("늘봄학교").run()
            self.assertFalse(test.exception)
            self.assertTrue(test.expander)
            test.run()
            self.assertTrue(test.expander)
            test.button(key="clear_chat").click().run()
            self.assertFalse(test.expander)
            self.assertEqual(len(test.chat_message), 1)
