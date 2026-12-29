from review_extraction.covidence_human import conditional, harmonize, item_value, parse_row, answers_to_row, _gate_of

ISB_NO_METHOD = "ISB recommendations explicitly stated, but no method described"


def _row():
    cells = ["3D optical system with markers; Inertial Measurement Unit (IMU)", None, None, None]
    cells += ["Yes", ISB_NO_METHOD, None, "ISB recommendations not followed / not explicitly stated, and alternative method described",
              "Axes are body/segment-oriented (e.g., scapula-based axes); Axes are built from anatomical landmarks", "I don\ufffdt know"]
    cells += ["No", None, None, None, None, None]  # clavicle
    cells += ["No", None, None, None, None, None]  # scapula
    cells += ["Yes", ISB_NO_METHOD, "\ufffdZ-up\ufffd convention", ISB_NO_METHOD, "SCS Option 2 from the ISB recommendations", None, ISB_NO_METHOD]
    for joint in range(6):
        cells += (["Yes", "ISB recommendations not followed / not explicitly stated, and alternative method described", "Rotations reported using another Euler sequence", "Not assessed", None]
                  if joint == 5 else ["No", None, None, None, None])
    return cells


def test_parse_and_harmonize():
    answers = harmonize(parse_row(_row()))
    assert answers["measurement_methods"] == ["skin_imu", "skin_markers_3d_optical"]
    assert answers["thorax_axes_construction"] == "isb_not_followed_alternative_described"
    assert answers["thorax_axes_construction_details"] == ["anatomical_landmarks", "body_or_segment_oriented"]
    assert answers["thorax_scs_origin"] == "i_dont_know"
    assert answers["clavicle_axes_orientation"] == "no_method_or_reference"
    assert answers["clavicle_axes_construction_details"] == ["not_applicable"]
    assert answers["humerus_axes_construction_isb_option"] == "isb_option_2"
    assert answers["thorax_axes_orientation_details"] == "not_applicable"
    assert answers["thorax_global_rotations"] == "not_assessed"
    assert answers["humerus_thorax_rotation_details"] == ["other_euler_sequence"]
    row = answers_to_row("cov1", answers)
    assert item_value(row, "measurement_methods") == "skin_imu|skin_markers_3d_optical"
    assert item_value(row, "humerus_thorax_rotations") == "isb_not_followed_alternative_described"


def test_conditional_masks_dependent_items():
    assert _gate_of("humerus_thorax_rotations") == "humerus_thorax_reported"
    assert _gate_of("humerus_scs_origin") == "humerus_used"
    assert _gate_of("thorax_used") is None
    a = {"x": answers_to_row("x", harmonize(parse_row(_row())))}
    b = {"x": dict(a["x"], clavicle_used="yes", humerus_used="no")}
    ca, cb = conditional(a, b)
    assert ca["x"]["humerus_scs_origin"] == cb["x"]["humerus_scs_origin"] == ""
    assert ca["x"]["thorax_scs_origin"] == "i_dont_know"
    assert ca["x"]["humerus_used"] == "yes"
