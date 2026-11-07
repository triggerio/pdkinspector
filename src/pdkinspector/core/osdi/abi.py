# SPDX-License-Identifier: GPL-3.0-or-later
"""ctypes mirror of the OSDI 0.5 C header (``osdi_0_5.h`` next to this file).

The header is the one of the pinned compiler: OpenVAF-Reloaded commit dd05b5e (the build shipped in
IIC-OSIC-TOOLS 2026.10, ``osdi_0.5_20260820-26-gdd05b5e``). It extends the tagged 0.5 header by
``OsdiDescriptor.jacobian_values``.

Only the layout lives here. The loader (:mod:`.library`) checks ``OSDI_DESCRIPTOR_SIZE`` exported
by each library against ``ctypes.sizeof(OsdiDescriptor)`` so that a layout change is detected
instead of silently misread.
"""

from __future__ import annotations

import ctypes as C

OSDI_VERSION_MAJOR = 0
OSDI_VERSION_MINOR = 5

# parameter / opvar flags
PARA_TY_MASK = 3
PARA_TY_REAL = 0
PARA_TY_INT = 1
PARA_TY_STR = 2
PARA_KIND_MASK = 3 << 30
PARA_KIND_MODEL = 0 << 30
PARA_KIND_INST = 1 << 30
PARA_KIND_OPVAR = 2 << 30

# access() flags
ACCESS_FLAG_READ = 0
ACCESS_FLAG_SET = 1
ACCESS_FLAG_INSTANCE = 4

# Jacobian entry flags
JACOBIAN_ENTRY_RESIST_CONST = 1
JACOBIAN_ENTRY_REACT_CONST = 2
JACOBIAN_ENTRY_RESIST = 4
JACOBIAN_ENTRY_REACT = 8

# eval() flags
CALC_RESIST_RESIDUAL = 1
CALC_REACT_RESIDUAL = 2
CALC_RESIST_JACOBIAN = 4
CALC_REACT_JACOBIAN = 8
CALC_NOISE = 16
CALC_OP = 32
CALC_RESIST_LIM_RHS = 64
CALC_REACT_LIM_RHS = 128
ENABLE_LIM = 256
INIT_LIM = 512
ANALYSIS_NOISE = 1024
ANALYSIS_DC = 2048
ANALYSIS_AC = 4096
ANALYSIS_TRAN = 8192
ANALYSIS_IC = 16384
ANALYSIS_STATIC = 32768
ANALYSIS_NODESET = 65536

# eval() return flags
EVAL_RET_FLAG_LIM = 1
EVAL_RET_FLAG_FATAL = 2
EVAL_RET_FLAG_FINISH = 4
EVAL_RET_FLAG_STOP = 8

# log levels
LOG_LVL_MASK = 7
LOG_LVL_DEBUG = 0
LOG_LVL_DISPLAY = 1
LOG_LVL_INFO = 2
LOG_LVL_WARN = 3
LOG_LVL_ERR = 4
LOG_LVL_FATAL = 5
LOG_FMT_ERR = 16

INIT_ERR_OUT_OF_BOUNDS = 1

NOISE_TYPE_WHITE = 0
NOISE_TYPE_FLICKER = 1
NOISE_TYPE_TABLE = 2

MODULEFLAG_ABSTIME = 1

UINT32_MAX = 0xFFFFFFFF

vp = C.c_void_p
u32 = C.c_uint32
dbl = C.c_double
dbl_p = C.POINTER(C.c_double)
char_p = C.c_char_p


class OsdiLimFunction(C.Structure):
    _fields_ = [("name", char_p), ("num_args", u32), ("func_ptr", vp)]


class OsdiSimParas(C.Structure):
    _fields_ = [
        ("names", C.POINTER(char_p)),
        ("vals", dbl_p),
        ("names_str", C.POINTER(char_p)),
        ("vals_str", C.POINTER(char_p)),
    ]


class OsdiSimInfo(C.Structure):
    _fields_ = [
        ("paras", OsdiSimParas),
        ("abstime", dbl),
        ("prev_solve", dbl_p),
        ("prev_state", dbl_p),
        ("next_state", dbl_p),
        ("flags", u32),
    ]


class OsdiInitErrorPayload(C.Union):
    _fields_ = [("parameter_id", u32)]


class OsdiInitError(C.Structure):
    _fields_ = [("code", u32), ("payload", OsdiInitErrorPayload)]


class OsdiInitInfo(C.Structure):
    _fields_ = [("flags", u32), ("num_errors", u32), ("errors", C.POINTER(OsdiInitError))]


class OsdiNodePair(C.Structure):
    _fields_ = [("node_1", u32), ("node_2", u32)]


class OsdiJacobianEntry(C.Structure):
    _fields_ = [("nodes", OsdiNodePair), ("react_ptr_off", u32), ("flags", u32)]


class OsdiJacobianValue(C.Structure):
    _fields_ = [
        ("resist_flags", u32),
        ("react_flags", u32),
        ("resist_off", u32),
        ("react_off", u32),
    ]


class OsdiNode(C.Structure):
    _fields_ = [
        ("name", char_p),
        ("units", char_p),
        ("residual_units", char_p),
        ("resist_residual_off", u32),
        ("react_residual_off", u32),
        ("resist_limit_rhs_off", u32),
        ("react_limit_rhs_off", u32),
        ("is_flow", C.c_bool),
    ]


class OsdiParamOpvar(C.Structure):
    _fields_ = [
        ("name", C.POINTER(char_p)),
        ("num_alias", u32),
        ("description", char_p),
        ("units", char_p),
        ("flags", u32),
        ("len", u32),
    ]


class OsdiNoiseSource(C.Structure):
    _fields_ = [("name", char_p), ("nodes", OsdiNodePair)]


class OsdiNatureRef(C.Structure):
    _fields_ = [("ref_type", u32), ("index", u32)]


class OsdiAbsDelay(C.Structure):
    _fields_ = [
        ("y_node", u32),
        ("z_node", u32),
        ("td_offset", u32),
        ("maxdelay_offset", u32),
    ]


# Function pointer types (signatures as in the header)
ACCESS_FN = C.CFUNCTYPE(vp, vp, vp, u32, u32)
SETUP_MODEL_FN = C.CFUNCTYPE(None, vp, vp, C.POINTER(OsdiSimParas), C.POINTER(OsdiInitInfo))
SETUP_INSTANCE_FN = C.CFUNCTYPE(
    None, vp, vp, vp, dbl, u32, C.POINTER(OsdiSimParas), C.POINTER(OsdiInitInfo)
)
EVAL_FN = C.CFUNCTYPE(u32, vp, vp, vp, C.POINTER(OsdiSimInfo))
LOAD_NOISE_FN = C.CFUNCTYPE(None, vp, vp, dbl, dbl_p)
LOAD_RESIDUAL_FN = C.CFUNCTYPE(None, vp, vp, dbl_p)
LOAD_SPICE_RHS_DC_FN = C.CFUNCTYPE(None, vp, vp, dbl_p, dbl_p)
LOAD_SPICE_RHS_TRAN_FN = C.CFUNCTYPE(None, vp, vp, dbl_p, dbl_p, dbl)
LOAD_JACOBIAN_RESIST_FN = C.CFUNCTYPE(None, vp, vp)
LOAD_JACOBIAN_REACT_FN = C.CFUNCTYPE(None, vp, vp, dbl)
GIVEN_FLAG_FN = C.CFUNCTYPE(u32, vp, u32)
WRITE_JACOBIAN_ARRAY_FN = C.CFUNCTYPE(None, vp, vp, dbl_p)
LOAD_JACOBIAN_OFFSET_FN = C.CFUNCTYPE(None, vp, vp, C.c_size_t)
LOAD_NOISE_PARAMS_FN = C.CFUNCTYPE(None, vp, vp, dbl_p, dbl_p)

# void (*osdi_log)(void *handle, char *msg, uint32_t lvl)
LOG_FN = C.CFUNCTYPE(None, vp, vp, u32)


class OsdiDescriptor(C.Structure):
    _fields_ = [
        ("name", char_p),
        ("num_nodes", u32),
        ("num_terminals", u32),
        ("nodes", C.POINTER(OsdiNode)),
        ("num_jacobian_entries", u32),
        ("jacobian_entries", C.POINTER(OsdiJacobianEntry)),
        ("num_collapsible", u32),
        ("collapsible", C.POINTER(OsdiNodePair)),
        ("collapsed_offset", u32),
        ("noise_sources", C.POINTER(OsdiNoiseSource)),
        ("num_noise_src", u32),
        ("num_params", u32),
        ("num_instance_params", u32),
        ("num_opvars", u32),
        ("param_opvar", C.POINTER(OsdiParamOpvar)),
        ("node_mapping_offset", u32),
        ("jacobian_ptr_resist_offset", u32),
        ("num_states", u32),
        ("state_idx_off", u32),
        ("bound_step_offset", u32),
        ("instance_size", u32),
        ("model_size", u32),
        ("access", ACCESS_FN),
        ("setup_model", SETUP_MODEL_FN),
        ("setup_instance", SETUP_INSTANCE_FN),
        ("eval", EVAL_FN),
        ("load_noise", LOAD_NOISE_FN),
        ("load_residual_resist", LOAD_RESIDUAL_FN),
        ("load_residual_react", LOAD_RESIDUAL_FN),
        ("load_limit_rhs_resist", LOAD_RESIDUAL_FN),
        ("load_limit_rhs_react", LOAD_RESIDUAL_FN),
        ("load_spice_rhs_dc", LOAD_SPICE_RHS_DC_FN),
        ("load_spice_rhs_tran", LOAD_SPICE_RHS_TRAN_FN),
        ("load_jacobian_resist", LOAD_JACOBIAN_RESIST_FN),
        ("load_jacobian_react", LOAD_JACOBIAN_REACT_FN),
        ("load_jacobian_tran", LOAD_JACOBIAN_REACT_FN),
        ("given_flag_model", GIVEN_FLAG_FN),
        ("given_flag_instance", GIVEN_FLAG_FN),
        ("num_resistive_jacobian_entries", u32),
        ("num_reactive_jacobian_entries", u32),
        ("write_jacobian_array_resist", WRITE_JACOBIAN_ARRAY_FN),
        ("write_jacobian_array_react", WRITE_JACOBIAN_ARRAY_FN),
        ("num_inputs", u32),
        ("inputs", C.POINTER(OsdiNodePair)),
        ("load_jacobian_with_offset_resist", LOAD_JACOBIAN_OFFSET_FN),
        ("load_jacobian_with_offset_react", LOAD_JACOBIAN_OFFSET_FN),
        ("unknown_nature", C.POINTER(OsdiNatureRef)),
        ("residual_nature", C.POINTER(OsdiNatureRef)),
        ("noise_source_type", C.POINTER(u32)),
        ("load_noise_params", LOAD_NOISE_PARAMS_FN),
        ("module_flags", u32),
        ("absdelay_count", u32),
        ("absdelays", C.POINTER(OsdiAbsDelay)),
        ("jacobian_values", C.POINTER(OsdiJacobianValue)),
    ]


class OsdiNature(C.Structure):
    _fields_ = [
        ("name", char_p),
        ("parent_type", u32),
        ("parent", u32),
        ("ddt", u32),
        ("idt", u32),
        ("attr_start", u32),
        ("num_attr", u32),
    ]


class OsdiDiscipline(C.Structure):
    _fields_ = [
        ("name", char_p),
        ("flow", u32),
        ("potential", u32),
        ("domain", u32),
        ("attr_start", u32),
        ("num_flow_attr", u32),
        ("num_potential_attr", u32),
        ("num_user_attr", u32),
    ]


class OsdiAttributeValue(C.Union):
    _fields_ = [("string", char_p), ("integer", C.c_int32), ("real", dbl)]


class OsdiAttribute(C.Structure):
    _fields_ = [("name", char_p), ("value_type", u32), ("value", OsdiAttributeValue)]
