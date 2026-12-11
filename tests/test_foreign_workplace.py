"""The site is Syria and Turkey only: ads whose place of work is abroad stay out, even when a Syrian city appears."""
from app import taxonomy as tx


def test_work_abroad_is_hidden():
    assert tx.is_foreign_non_target("فني مخبر أسنان. الاستعداد للسفر والإقامة في أربيل ( دهوك ) – العراق")
    assert tx.is_foreign_non_target("مطلوب فيزيائي طبي للعمل في أبوظبي، الإمارات العربية المتحدة. المقابلات في دمشق",
                                    has_local_city=True)
    assert tx.is_foreign_non_target("مكان العمل: بيروت - لبنان", has_local_city=True)


def test_mentions_that_are_not_the_workplace_stay():
    # experience gained abroad, recruiting for abroad, street names, remote work open to Syria
    assert not tx.is_foreign_non_target("مدير مبيعات، خبرة بالعمل في السعودية أو الإمارات، الدوام في دمشق", has_local_city=True)
    assert not tx.is_foreign_non_target("HR Recruiter مهمته استقطاب وتوظيف موظفين للعمل في الإمارات", has_local_city=True)
    assert not tx.is_foreign_non_target("مكان العمل: حلب - حريتان – شارع بغداد", has_local_city=True)
    assert not tx.is_foreign_non_target("للعمل في صيدلية في شارع بغداد #دمشق", has_local_city=True)
    assert not tx.is_foreign_non_target("Location: Remote — Egypt or Syria only", has_local_city=True)
    assert not tx.is_foreign_non_target("منظمة تعمل في سوريا ولبنان والأردن، مكان العمل: دمشق", has_local_city=True)
