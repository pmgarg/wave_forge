// Transceiver_core: FPGA implementation (fpga_sv) of the library Transceiver (FPGA-XCVR).
//
// The same transceiver as the C reference logic (library/user/Transceiver/Transceiver_logic.h),
// in RTL: a host model in digital loopback, nothing here drives RF hardware. Behaviour, status
// codes, error codes, events and counters follow the C model; the differences are listed below.
//
//  - Transceiver time is the PL time counter (time_ns, fpga_time.input), which the generated top
//    keeps equal to the platform terminal time in the Verilated simulation (time coupling 2).
//  - Control arrives through the AXI4-Lite command mailbox (one command at a time, cmd_*), with
//    the replies of create, stop, tune and the time query on rep_*. Commands with a length other
//    than their message size are refused (error 8; a reply with status -1, or valid false).
//  - Requests whose fields lie outside the ranges declared in the model are refused as the
//    generated receive shim of the C implementations refuses them (error 8 with detail 0; create,
//    tune and the time query still answered).
//  - Sample blocks arrive on tx0 (AXI4-Stream, 263 beats of 32 bits per XcvrSampleBlock). A free
//    hold slot is reserved when a block starts; the block is judged when its last beat has
//    arrived, as the C model judges a whole message: a packet of the wrong length or with fields
//    outside their ranges (error 8, detail 0), silenced (9), unknown burst (6), bad block (8),
//    late (underflow, error 2), no slot (error 3). An accepted block is held until air +
//    loopback_delay_ns, then sent on rx0 with time_ns = that time and flag 4. Blocks of a channel
//    with no receive peer go on air but are not returned. A stop that cuts a held block trims it
//    and measures its peak again over the samples it keeps (the AGC level of the C model).
//  - Receive packets (XCVR-LAST, TS-0008 RxPacketsLengthControl): a released block goes out on
//    rx0 as packets of rx_packet_length samples (rx_packets.set_length, 1..256, mailbox op 8 and
//    reply 4), the last one shorter. The length is latched at the release: a new length applies
//    from the next block. Packet k is stamped burst start + loopback delay + (first_sample + kL)
//    / rate, computed by a second divider while the egress waits between packets; flag 1 stays
//    on the first packet, flag 2 on the last, which also gets flag 8; payload words from the
//    packet's count on are zero. The AGC measures the whole block once, at its release.
//
// Checked against the C model by a differential testbench (tests/fpga/xcvr): the same random
// requests at the same times, every output and counter compared byte for byte.
//  - Bursts: now / relative / absolute / strobed, overlap and half-duplex checks, late refusal,
//    stop (at once or after a number of samples), presets applied at a burst start, strobes
//    (mgmt.strobe and the periodic source strobe_period_ns), strobe timeouts, radio silence,
//    reset with the RESETTING state for reset_duration_ns, the error reaction policy, the
//    simulated AGC (integer arithmetic identical to the C model), channel state events (kind 9).
//  - Tables: 16 bursts, 32 held blocks, 8 presets, 4 pending tunings, 1..4 channels per
//    direction (tx_channels / rx_channels, clamped to 1..4 as in the C model).
//
// Differences from the C model, by construction of a hardware design:
//  - Work is sequential (one engine; a division takes 64 cycles), so decisions use the time at
//    which the engine handles a command, a block or a service pass. Events carry the planned
//    times (burst start and end, release, strobe), as in the C model.
//  - rx0, events, errors and gain are AXI4-Stream masters: a busy consumer applies
//    back-pressure instead of losing a block, so rx0 never reports an overflow (error 3 means
//    "no free hold slot" only). Up to 32 events, 16 errors and 8 gain reports wait in queues;
//    the engine waits when a queue is full.
//  - Readonly capability properties are constants of this design (the values of the component
//    definition).
//  - Only AXI4-Stream data width 32 (the width of every board pack) is supported.
//
// Hand-written library logic (not generated). Simulated with Verilator in the transceiver
// loopback example (deployment host_fpga); not synthesised or timed by the WaveForge project.
// wf:tb stream-model=none
`default_nettype none

module Transceiver_core #(
    parameter  int unsigned DATA_W = 32,
    localparam int unsigned KEEP_W = DATA_W / 8
) (
    input  wire logic               clk,
    input  wire logic               rst_n,
    input  wire logic               enable,
    output      logic [31:0]        status,
    input  wire logic [63:0]        time_ns,

    // properties
    input  wire logic [7:0]         prop_tx_channels,
    input  wire logic [7:0]         prop_rx_channels,
    output      logic [0:0]         prop_full_duplex,
    output      logic [63:0]        prop_min_carrier_hz,
    output      logic [63:0]        prop_max_carrier_hz,
    output      logic [31:0]        prop_max_sample_rate_hz,
    output      logic [31:0]        prop_min_gain_mdb,
    output      logic [31:0]        prop_max_gain_mdb,
    output      logic [31:0]        prop_tuning_duration_ns,
    output      logic [7:0]         prop_time_coupling,
    output      logic [31:0]        prop_time_uncertainty_ns,
    input  wire logic [31:0]        prop_min_lead_time_ns,
    input  wire logic [31:0]        prop_loopback_delay_ns,
    input  wire logic [31:0]        prop_reset_duration_ns,
    input  wire logic [31:0]        prop_strobe_timeout_ns,
    input  wire logic [31:0]        prop_strobe_period_ns,
    input  wire logic [31:0]        prop_error_policy,
    input  wire logic [0:0]         prop_agc_enabled,
    input  wire logic [31:0]        prop_agc_target_mdbfs,
    input  wire logic [31:0]        prop_agc_attack_mdb,
    input  wire logic [31:0]        prop_agc_decay_mdb,
    output      logic [7:0]         prop_tx_state,
    output      logic [7:0]         prop_rx_state,
    output      logic [31:0]        prop_channel_states,
    output      logic [31:0]        prop_bursts_started,
    output      logic [31:0]        prop_bursts_done,
    output      logic [31:0]        prop_late_requests,
    output      logic [31:0]        prop_tx_blocks,
    output      logic [31:0]        prop_rx_blocks,
    output      logic [31:0]        prop_tx_underflows,
    output      logic [31:0]        prop_rx_overflows,
    output      logic [31:0]        prop_tx_discarded,
    output      logic [31:0]        prop_strobes,
    output      logic [31:0]        prop_strobe_timeouts,
    output      logic [31:0]        prop_policy_actions,
    output      logic [31:0]        prop_agc_changes,
    output      logic [31:0]        prop_rx_packet_length,

    // AXI4-Lite command mailbox
    input  wire logic               cmd_valid,
    output      logic               cmd_ready,
    input  wire logic [7:0]         cmd_op,
    input  wire logic [15:0]        cmd_len,
    input  wire logic [287:0]       cmd_args,
    output      logic               rep_valid,
    input  wire logic               rep_ready,
    output      logic [7:0]         rep_op,
    output      logic [15:0]        rep_len,
    output      logic [287:0]       rep_data,

    // provides port 'tx0' (message XcvrSampleBlock): AXI4-Stream slave
    input  wire logic [DATA_W-1:0]  s_tx0_tdata,
    input  wire logic [KEEP_W-1:0]  s_tx0_tkeep,
    input  wire logic               s_tx0_tlast,
    input  wire logic               s_tx0_tvalid,
    output      logic               s_tx0_tready,

    // uses port 'rx0' (message XcvrSampleBlock): AXI4-Stream master
    output      logic [DATA_W-1:0]  m_rx0_tdata,
    output      logic [KEEP_W-1:0]  m_rx0_tkeep,
    output      logic               m_rx0_tlast,
    output      logic               m_rx0_tvalid,
    input  wire logic               m_rx0_tready,

    // uses port 'events' (message XcvrEvent): AXI4-Stream master
    output      logic [DATA_W-1:0]  m_events_tdata,
    output      logic [KEEP_W-1:0]  m_events_tkeep,
    output      logic               m_events_tlast,
    output      logic               m_events_tvalid,
    input  wire logic               m_events_tready,

    // uses port 'errors' (message XcvrError): AXI4-Stream master
    output      logic [DATA_W-1:0]  m_errors_tdata,
    output      logic [KEEP_W-1:0]  m_errors_tkeep,
    output      logic               m_errors_tlast,
    output      logic               m_errors_tvalid,
    input  wire logic               m_errors_tready,

    // uses port 'gain' (message XcvrGainReport): AXI4-Stream master
    output      logic [DATA_W-1:0]  m_gain_tdata,
    output      logic [KEEP_W-1:0]  m_gain_tkeep,
    output      logic               m_gain_tlast,
    output      logic               m_gain_tvalid,
    input  wire logic               m_gain_tready
);

    import Transceiver_regs_pkg::*;

    if (DATA_W != 32) begin : g_bad_width
        $error("Transceiver_core supports AXI4-Stream data width 32 only");
    end

    // ------------------------------------------------------------------ constants
    localparam int unsigned NB = 16;            // bursts
    localparam int unsigned NH = 32;            // held blocks
    localparam int unsigned NP = 8;             // tuning presets
    localparam int unsigned NT = 4;             // pending tunings
    localparam int unsigned NC = 4;             // channels per direction
    localparam int unsigned HDR_WORDS = 7;      // 28 header bytes of XcvrSampleBlock
    localparam int unsigned PAY_WORDS = 256;    // 256 samples x (i16 I, i16 Q)
    localparam int unsigned BLK_WORDS = HDR_WORDS + PAY_WORDS;   // 1052 bytes

    localparam logic [63:0] OPEN_END       = 64'hFFFF_FFFF_FFFF_FFFF;
    localparam logic [15:0] NO_PRESET      = 16'hFFFF;
    localparam logic [63:0] NS_PER_S       = 64'd1_000_000_000;

    // capabilities (the component definition's values)
    localparam logic        FULL_DUPLEX    = 1'b1;
    localparam logic [63:0] MIN_CARRIER_HZ = 64'd70_000_000;
    localparam logic [63:0] MAX_CARRIER_HZ = 64'd6_000_000_000;
    localparam logic [31:0] MAX_RATE_HZ    = 32'd61_440_000;
    localparam int          MIN_GAIN_MDB   = 0;
    localparam int          MAX_GAIN_MDB   = 73000;
    localparam logic [31:0] TUNING_NS      = 32'd100_000;
    localparam logic [7:0]  TIME_COUPLING  = 8'd2;
    localparam logic [31:0] TIME_UNC_NS    = 32'd1000;
    localparam logic [31:0] DEFAULT_RATE   = 32'd1_000_000;

    // status, events, errors, states, flags (as in Transceiver_logic.h)
    localparam logic [31:0] ST_OK = 32'd0, ST_BAD_PARAM = -32'sd1, ST_LATE = -32'sd2, ST_OVERLAP = -32'sd3,
                            ST_SILENCED = -32'sd4, ST_UNKNOWN = -32'sd5, ST_NO_ROOM = -32'sd7, ST_BUSY = -32'sd8;
    localparam logic [7:0]  EV_TX_STARTED = 8'd1, EV_TX_STOPPED = 8'd2, EV_RX_STARTED = 8'd3, EV_RX_STOPPED = 8'd4,
                            EV_SILENCE_ON = 8'd5, EV_SILENCE_OFF = 8'd6, EV_RESET = 8'd7, EV_TUNED = 8'd8,
                            EV_STATE = 8'd9, EV_STROBE = 8'd10;
    localparam logic [15:0] ER_LATE_START = 16'd1, ER_UNDERFLOW = 16'd2, ER_OVERFLOW = 16'd3, ER_OVERLAP = 16'd4,
                            ER_LATE_TUNING = 16'd5, ER_UNKNOWN_BURST = 16'd6, ER_BAD_PARAM = 16'd8,
                            ER_SILENCED = 16'd9, ER_STROBE_TIMEOUT = 16'd10, ER_BUSY = 16'd11;
    localparam logic [7:0]  STATE_IDLE = 8'd0, STATE_TUNING = 8'd1, STATE_PROCESSING = 8'd2, STATE_RESETTING = 8'd3;
    localparam logic [7:0]  FLAG_START = 8'h01, FLAG_END = 8'h02, FLAG_TIME_VALID = 8'h04, FLAG_LAST_PKT = 8'h08;

    // message sizes (bytes) of the commands
    localparam logic [15:0] LEN_CREATE = 16'd29, LEN_STOP = 16'd8, LEN_TUNE = 16'd32, LEN_LOCK = 16'd2,
                            LEN_RESET = 16'd1, LEN_SILENCE = 16'd1, LEN_STROBE = 16'd9, LEN_TIME = 16'd1,
                            LEN_PKT_LEN = 16'd4;

    // ------------------------------------------------------------------ helpers
    function automatic logic [127:0] mk_event(input logic [7:0] kind, input logic [7:0] mask, input logic [31:0] id,
                                              input logic [63:0] t, input logic [7:0] dir, input logic [7:0] state);
        return {state, dir, t, id, mask, kind};
    endfunction

    function automatic logic [151:0] mk_error(input logic [15:0] code, input logic [7:0] mask, input logic [31:0] id,
                                              input logic [63:0] t, input logic [63:0] detail);
        return {(detail > 64'hFFFF_FFFF) ? 32'hFFFF_FFFF : detail[31:0], t, id, mask, code};
    endfunction

    function automatic logic [111:0] mk_gain(input logic [7:0] ch, input logic [31:0] gain, input logic [63:0] from,
                                             input logic locked);
        return {7'd0, locked, from, gain, ch};
    endfunction

    // flags of a receive packet: burst start on the first packet of the block, burst end and
    // "last packet of the block" on its last, time valid on all
    function automatic logic [7:0] pkt_flags(input logic [7:0] hflags, input logic first, input logic last);
        return FLAG_TIME_VALID | (first ? (hflags & FLAG_START) : 8'd0) | (last ? ((hflags & FLAG_END) | FLAG_LAST_PKT) : 8'd0);
    endfunction

    function automatic logic [63:0] max64(input logic [63:0] a, input logic [63:0] b);
        return a > b ? a : b;
    endfunction

    function automatic logic [2:0] clamp_ch(input logic [7:0] n);
        return n < 8'd1 ? 3'd1 : (n > 8'(NC) ? 3'(NC) : n[2:0]);
    endfunction

    // ------------------------------------------------------------------ state
    // bursts
    logic        b_used [NB], b_started [NB], b_done [NB], b_aborted [NB], b_strobed [NB];
    logic        b_dir [NB];
    logic [7:0]  b_mask [NB];
    logic [15:0] b_preset [NB];
    logic [31:0] b_id [NB], b_len [NB], b_rate [NB];
    logic [63:0] b_start [NB], b_end [NB], b_delay [NB], b_deadline [NB];
    // held blocks (the samples are in pay_mem)
    logic        h_used [NH], h_fill [NH], h_rel [NH];
    logic        h_trim [NH];                    // count cut by a stop: the peak is measured again
    logic [7:0]  h_chan [NH], h_flags [NH];
    logic [15:0] h_count [NH], h_peak [NH];
    logic [31:0] h_id [NH], h_seq [NH];
    logic [63:0] h_first [NH], h_release [NH];
    logic [63:0] h_base [NH];                    // burst start + loopback delay (packet stamps)
    logic [31:0] h_rate [NH];                    // the burst's sample rate (packet stamps)
    // presets and pending tunings
    logic        p_valid [NP];
    logic [63:0] p_carrier [NP];
    logic [31:0] p_rate [NP], p_bw [NP], p_gain [NP];
    logic        t_used [NT];
    logic [2:0]  t_preset [NT];
    logic [63:0] t_at [NT];
    // front end
    logic [63:0] cur_carrier;
    logic [31:0] cur_rate, cur_bw, cur_gain;
    logic [63:0] settled_q;
    logic [3:0]  lock_mask_q;
    logic [31:0] rx_gain [NC];
    logic        silenced_q;
    logic [63:0] res_until [2][NC];
    logic        reset_pending_q;
    logic [7:0]  reset_mask_q;
    logic [63:0] reset_done_q;
    logic [7:0]  last_state [2][NC];
    logic [63:0] next_strobe_q, last_strobe_q, last_start_q;
    logic        has_last_strobe_q, has_last_start_q;
    logic        has_last [2];
    logic [63:0] last_end [2];
    // counters
    logic [31:0] c_started, c_done, c_late, c_txb, c_rxb, c_under, c_over, c_disc, c_strobes, c_stimeouts,
                 c_policy, c_agc, c_badcmd;
    logic [31:0] chan_states_q;
    logic [7:0]  tx_state_q, rx_state_q;
    logic [8:0]  pkt_len_q;                      // receive packet length, 1..256 (rx_packets.set_length)

    logic [2:0] tx_n, rx_n;
    logic [7:0] all_tx, all_rx;
    assign tx_n   = clamp_ch(prop_tx_channels);
    assign rx_n   = clamp_ch(prop_rx_channels);
    assign all_tx = 8'((1 << tx_n) - 1);
    assign all_rx = 8'((1 << rx_n) - 1);

    logic [63:0] now_q;             // the time of the operation in hand (command, block or service pass)

    // ------------------------------------------------------------------ table searches
    function automatic logic [4:0] find_burst(input logic [31:0] id, input logic live_only);   // {found, index}
        for (int i = 0; i < NB; i++) begin
            if (b_used[i] && b_id[i] == id && !(live_only && b_done[i])) return {1'b1, 4'(i)};
        end
        return 5'd0;
    endfunction

    // free slot, else the ended burst that ended first
    function automatic logic [4:0] new_slot();
        logic        have;
        logic [3:0]  idx;
        logic [63:0] best;
        have = 1'b0; idx = '0; best = '0;
        for (int i = 0; i < NB; i++) begin
            if (!b_used[i]) return {1'b1, 4'(i)};
        end
        for (int i = 0; i < NB; i++) begin
            if (b_done[i] && (!have || b_end[i] < best)) begin
                have = 1'b1; idx = 4'(i); best = b_end[i];
            end
        end
        return {have, idx};
    endfunction

    function automatic logic burst_live(input logic [31:0] id);
        for (int i = 0; i < NB; i++) begin
            if (b_used[i] && b_id[i] == id && !b_done[i]) return 1'b1;
        end
        return 1'b0;
    endfunction

    // the live, scheduled burst whose interval meets [s, e) and conflicts: {found, index}
    function automatic logic [4:0] overlapping(input logic dir, input logic [7:0] mask, input logic [63:0] s,
                                               input logic [63:0] e);
        for (int i = 0; i < NB; i++) begin
            if (b_used[i] && !b_done[i] && !b_strobed[i] &&
                ((b_dir[i] == dir) ? ((b_mask[i] & mask) != 8'd0) : !FULL_DUPLEX) &&
                s < b_end[i] && b_start[i] < e) return {1'b1, 4'(i)};
        end
        return 5'd0;
    endfunction

    function automatic logic resetting(input logic dir, input logic [7:0] mask, input logic [63:0] now);
        for (int c = 0; c < NC; c++) begin
            if (mask[c] && now < res_until[dir][c]) return 1'b1;
        end
        return 1'b0;
    endfunction

    function automatic logic [7:0] state_of(input logic dir, input logic [1:0] c, input logic [63:0] now);
        if (now < res_until[dir][c]) return STATE_RESETTING;
        for (int i = 0; i < NB; i++) begin
            if (b_used[i] && b_started[i] && !b_done[i] && b_dir[i] == dir && b_mask[i][{1'b0, c}]) return STATE_PROCESSING;
        end
        return now < settled_q ? STATE_TUNING : STATE_IDLE;
    endfunction

    function automatic logic [1:0] policy(input logic [15:0] code);
        logic [1:0] p;
        if (code == 16'd0 || code > 16'd16) return 2'd0;
        p = 2'(prop_error_policy >> (2 * (code - 16'd1)));
        return p == 2'd3 ? 2'd0 : p;
    endfunction

    // ------------------------------------------------------------------ divider (one, shared)
    logic        dv_start, dv_busy, dv_done, dv_zero;
    logic [63:0] dv_a, dv_q;
    logic [31:0] dv_b, dv_r;
    wf_divu #(.N(64), .D(32)) u_div (
        .clk (clk), .rst_n (rst_n), .start (dv_start), .dividend (dv_a), .divisor (dv_b),
        .busy (dv_busy), .done (dv_done), .quotient (dv_q), .remainder (dv_r), .div_by_zero (dv_zero)
    );

    // ------------------------------------------------------------------ message queues
    logic         ev_pend, er_pend, gn_pend, ev_rdy, er_rdy, gn_rdy;
    logic [127:0] ev_msg;
    logic [151:0] er_msg;
    logic [111:0] gn_msg;
    logic [5:0]   ev_level;
    logic [4:0]   er_level;
    logic [3:0]   gn_level;

    wf_axis_msg_out #(.BYTES(16), .DEPTH(32), .DATA_W(DATA_W)) u_events (
        .clk (clk), .rst_n (rst_n), .s_msg (ev_msg), .s_valid (ev_pend), .s_ready (ev_rdy),
        .m_tdata (m_events_tdata), .m_tkeep (m_events_tkeep), .m_tlast (m_events_tlast),
        .m_tvalid (m_events_tvalid), .m_tready (m_events_tready), .level (ev_level)
    );
    wf_axis_msg_out #(.BYTES(19), .DEPTH(16), .DATA_W(DATA_W)) u_errors (
        .clk (clk), .rst_n (rst_n), .s_msg (er_msg), .s_valid (er_pend), .s_ready (er_rdy),
        .m_tdata (m_errors_tdata), .m_tkeep (m_errors_tkeep), .m_tlast (m_errors_tlast),
        .m_tvalid (m_errors_tvalid), .m_tready (m_errors_tready), .level (er_level)
    );
    wf_axis_msg_out #(.BYTES(14), .DEPTH(8), .DATA_W(DATA_W)) u_gain (
        .clk (clk), .rst_n (rst_n), .s_msg (gn_msg), .s_valid (gn_pend), .s_ready (gn_rdy),
        .m_tdata (m_gain_tdata), .m_tkeep (m_gain_tkeep), .m_tlast (m_gain_tlast),
        .m_tvalid (m_gain_tvalid), .m_tready (m_gain_tready), .level (gn_level)
    );

    // ------------------------------------------------------------------ sample memory
    // NH slots of PAY_WORDS words: one write port (tx0 ingest), one registered read port (rx0).
    logic [31:0] pay_mem [NH * PAY_WORDS];
    logic        mem_we;
    logic [12:0] mem_waddr, mem_raddr;
    logic [31:0] mem_wdata, mem_rdata;
    // the peak scan of trimmed blocks (S_PK*) reads the memory too
    logic        pk_act, pk_rv;
    logic [4:0]  pk_slot;
    logic [8:0]  pk_w;
    logic [15:0] pk_n, pk_peak;

    always_ff @(posedge clk) begin
        if (mem_we) pay_mem[mem_waddr] <= mem_wdata;
        mem_rdata <= pay_mem[mem_raddr];
    end

    // ------------------------------------------------------------------ tx0 ingest
    typedef enum logic [1:0] {IN_IDLE, IN_RX, IN_WAIT} in_t;
    in_t         in_st;
    logic [8:0]  in_beat;           // beats of the current packet (saturates)
    logic [223:0] in_hdr;
    logic [4:0]  in_slot;
    logic        in_slot_ok;
    logic [15:0] in_peak;
    logic        in_fire;
    logic [5:0]  free_hold;         // {found, index}: a hold slot neither used, filling nor on air

    always_comb begin
        free_hold = 6'd0;
        for (int k = NH - 1; k >= 0; k--) begin
            if (!h_used[k] && !h_fill[k] && !h_rel[k]) free_hold = {1'b1, 5'(k)};
        end
    end

    assign s_tx0_tready = enable && in_st != IN_WAIT;
    assign in_fire      = s_tx0_tvalid && s_tx0_tready;

    logic       in_slot_ok_now;
    logic [4:0] in_slot_now;
    assign in_slot_ok_now = in_st == IN_IDLE ? free_hold[5] : in_slot_ok;
    assign in_slot_now    = in_st == IN_IDLE ? free_hold[4:0] : in_slot;

    // the header word index and the payload write
    logic [8:0] in_word;            // word index of this beat in the packet
    assign in_word   = in_st == IN_IDLE ? 9'd0 : in_beat;
    assign mem_we    = in_fire && in_slot_ok_now && in_word >= 9'(HDR_WORDS) && in_word < 9'(BLK_WORDS);
    assign mem_waddr = {in_slot_now, 8'(in_word - 9'(HDR_WORDS))};
    assign mem_wdata = s_tx0_tdata;

    function automatic logic [15:0] word_peak_of(input logic [31:0] w);
        logic [15:0] a, b;
        a = w[15] ? 16'(-w[15:0]) : w[15:0];
        b = w[31] ? 16'(-w[31:16]) : w[31:16];
        return a > b ? a : b;
    endfunction

    // peak |I|, |Q| over the samples within count (AGC level)
    logic [15:0] word_peak;
    logic        in_sample;
    assign word_peak = word_peak_of(s_tx0_tdata);
    assign in_sample = in_word >= 9'(HDR_WORDS) && in_word < 9'(BLK_WORDS) &&
                       {7'd0, in_word - 9'(HDR_WORDS)} < in_hdr[223:208];

    // header fields of the block waiting for the engine
    logic [7:0]  hd_chan, hd_flags;
    logic [31:0] hd_id, hd_seq;
    logic [63:0] hd_first, hd_time;
    logic [15:0] hd_count;
    assign hd_chan  = in_hdr[7:0];
    assign hd_flags = in_hdr[15:8];
    assign hd_id    = in_hdr[47:16];
    assign hd_seq   = in_hdr[79:48];
    assign hd_first = in_hdr[143:80];
    assign hd_time  = in_hdr[207:144];
    assign hd_count = in_hdr[223:208];

    // ------------------------------------------------------------------ rx0 egress
    // One released block at a time, as packets of eg_len samples (latched at the release). The
    // stamp of every packet after the first is divided by a second divider (u_div_eg) while the
    // egress waits between packets (eg_wait, tvalid low).
    logic        eg_busy;                        // from the release to the end of the block's last packet
    logic        eg_wait;                        // between two packets: the next stamp is being divided
    logic [4:0]  eg_slot;
    logic [8:0]  eg_beat;
    logic [223:0] eg_hdr;
    logic [8:0]  eg_len;                         // packet length, 1..256
    logic [8:0]  eg_off;                         // first sample of the packet in its block
    logic [15:0] eg_cnt;                         // samples of the packet
    logic        eg_fire, eg_done;
    logic [8:0]  eg_next;
    logic [8:0]  eg_word;                        // payload word of this beat in the packet
    assign m_rx0_tvalid = eg_busy && !eg_wait;
    assign m_rx0_tkeep  = '1;
    assign m_rx0_tlast  = eg_beat == 9'(BLK_WORDS - 1);
    assign eg_word      = eg_beat - 9'(HDR_WORDS);
    assign m_rx0_tdata  = eg_beat < 9'(HDR_WORDS) ? eg_hdr[32*eg_beat[2:0] +: 32]
                        : ({7'd0, eg_word} < eg_cnt ? mem_rdata : 32'd0);   // zero from count on
    assign eg_fire      = m_rx0_tvalid && m_rx0_tready;
    assign eg_done      = eg_fire && m_rx0_tlast;   // the end of a packet
    assign eg_next      = eg_fire ? eg_beat + 9'd1 : eg_beat;
    // the word of the next beat is read one cycle ahead (sample offset + word); the peak scan of a
    // trimmed block takes the read port while the egress is idle (it waits for that, and no
    // release starts meanwhile); past the count the word read is not used (its bit 8 neither)
    logic [8:0]  eg_raddr;
    assign eg_raddr     = eg_off + eg_next - 9'(HDR_WORDS);
    assign mem_raddr    = pk_act ? {pk_slot, pk_w[7:0]}
                                 : {eg_slot, eg_next >= 9'(HDR_WORDS) ? eg_raddr[7:0] : 8'd0};

    // the egress divider: (first_sample + offset) * 1e9 / rate for the stamp of the next packet
    logic        ed_start, ed_busy, ed_done, ed_zero;
    logic [63:0] ed_a, ed_q;
    logic [31:0] ed_b, ed_r;
    wf_divu #(.N(64), .D(32)) u_div_eg (
        .clk (clk), .rst_n (rst_n), .start (ed_start), .dividend (ed_a), .divisor (ed_b),
        .busy (ed_busy), .done (ed_done), .quotient (ed_q), .remainder (ed_r), .div_by_zero (ed_zero)
    );

    // the earliest held block due now: {found, index}
    logic [5:0]  due_hold;
    always_comb begin
        logic [63:0] best;
        due_hold = 6'd0;
        best     = '0;
        for (int k = 0; k < NH; k++) begin
            if (h_used[k] && !h_rel[k] && h_release[k] <= now_q && (!due_hold[5] || h_release[k] < best)) begin
                due_hold = {1'b1, 5'(k)};
                best     = h_release[k];
            end
        end
    end

    // a held block whose count a stop cut: {found, index}
    logic [5:0]  trim_hold;
    always_comb begin
        trim_hold = 6'd0;
        for (int k = NH - 1; k >= 0; k--) begin
            if (h_trim[k]) trim_hold = {1'b1, 5'(k)};
        end
    end

    // ------------------------------------------------------------------ engine
    typedef enum logic [6:0] {
        S_IDLE,
        S_CMD,
        S_CR0, S_CR_STROBED, S_CR_LATE, S_CR_DIV, S_CR_OVL, S_CR_ACK,
        S_SP0, S_SP_DIV, S_SP_ACKB, S_SP_ACK, S_PK0, S_PK1,
        S_TU0, S_TU1, S_TU2, S_TU3, S_TU_ACK,
        S_LK0,
        S_RS0, S_RS1,
        S_SI0, S_SI1,
        S_SB0, S_SB1,
        S_TM0,
        S_PL0, S_PL_ACK,
        S_BADLEN, S_BADLEN_REP,
        S_TX0, S_TX_DIV, S_TX1, S_TXS, S_TXD,
        S_SV0, S_SV1, S_SV1A, S_SV1B, S_SV1C, S_SV2, S_SV2B, S_SV2C, S_SV3, S_SV3B, S_SV4, S_SV4B, S_SV4C, S_SV4D,
        S_SV5, S_SV6,
        S_AP0, S_AP1,
        S_EB0, S_EB1,
        S_AA0, S_AA1,
        S_RC0, S_RC1,
        S_RE0, S_RE1,
        S_ST0, S_ST1, S_ST2, S_ST3, S_ST4,
        S_AG0, S_AG1, S_AG2,
        S_PB0, S_PB1
    } st_t;

    st_t st_q, ret_eb, ret_aa, ret_rc, ret_re, ret_st, ret_ap, ret_pb, ret_ag;
    st_t         pk_ret;                         // where the peak scan returns (S_PK*)

    logic [7:0]   op_q;
    logic [15:0]  len_q;
    logic [287:0] args_q;
    logic         rep_valid_q;
    logic [7:0]   rep_op_q;
    logic [15:0]  rep_len_q;
    logic [287:0] rep_data_q;

    // command fields (little-endian wire encoding)
    logic [31:0] cr_id, cr_len;     logic [7:0] cr_dir, cr_mask, cr_when; logic [63:0] cr_start, cr_delay;
    logic [15:0] cr_preset;
    assign cr_id = args_q[31:0];    assign cr_dir = args_q[39:32]; assign cr_mask = args_q[47:40];
    assign cr_when = args_q[55:48]; assign cr_start = args_q[119:56]; assign cr_delay = args_q[183:120];
    assign cr_len = args_q[215:184]; assign cr_preset = args_q[231:216];
    logic [31:0] sp_id, sp_after;
    assign sp_id = args_q[31:0];    assign sp_after = args_q[63:32];
    logic [15:0] tu_preset; logic [7:0] tu_mask, tu_apply; logic [63:0] tu_carrier, tu_at; logic [31:0] tu_gain,
                 tu_rate, tu_bw;
    assign tu_preset = args_q[15:0]; assign tu_mask = args_q[23:16]; assign tu_apply = args_q[31:24];
    assign tu_carrier = args_q[95:32]; assign tu_gain = args_q[127:96]; assign tu_rate = args_q[159:128];
    assign tu_bw = args_q[191:160]; assign tu_at = args_q[255:192];

    // engine registers
    logic        busy_cmd;                         // a command is being handled (its reply is due)
    logic [3:0]  bi;                               // burst index of the operation in hand
    logic [63:0] t_start, t_end, t_eff;
    logic [31:0] t_rate, t_status;
    logic [63:0] t_ack_when;
    logic [63:0] tq_carrier;
    logic [31:0] tq_bw, tq_gain;
    logic        t_neg;
    // subroutine arguments
    logic [3:0]  eb_i;      logic [63:0] eb_at;   logic eb_abort;
    logic [1:0]  aa_dir;    logic [7:0] aa_mask;  logic [4:0] aa_i;       // aa_dir: 0 tx, 1 rx, 2 both
    logic [1:0]  rc_dir;    logic [7:0] rc_mask;  logic [63:0] rc_until;
    logic [15:0] re_code;   logic [31:0] re_id;   logic re_dir; logic [7:0] re_mask;
    logic [7:0]  sb_mask;   logic [63:0] sb_t, sb_s, sb_e; logic [4:0] sb_i; logic [4:0] sb_n;
    logic [2:0]  ap_p;      logic [63:0] ap_eff;  logic [2:0] ap_ch;
    logic [3:0]  pb_i;
    logic [1:0]  ag_ch;     logic [15:0] ag_peak; logic [63:0] ag_at, ag_m; logic [4:0] ag_k; logic [15:0] ag_frac;
    logic [4:0]  ag_n;      logic ag_neg;
    logic [4:0]  sv_i;      logic [2:0] sv_j;     logic [63:0] sv_t;
    logic [4:0]  tx_slot;   logic tx_slot_ok;     logic [8:0] tx_beats; logic [63:0] tx_air; logic [15:0] tx_peak;

    assign cmd_ready = st_q == S_IDLE && in_st != IN_WAIT && !rep_valid_q && enable;
    assign rep_valid = rep_valid_q;
    assign rep_op    = rep_op_q;
    assign rep_len   = rep_len_q;
    assign rep_data  = rep_data_q;

    // the burst of the operation in hand (indexed reads)
    logic [3:0] bx;
    assign bx = bi;

    // msb index of a 16-bit value (AGC)
    function automatic logic [4:0] msb16(input logic [15:0] v);
        for (int k = 15; k >= 0; k--) begin
            if (v[k]) return 5'(k);
        end
        return 5'd0;
    endfunction

    // the chosen burst slot for a new burst
    logic [4:0] ns;
    assign ns = new_slot();

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            st_q <= S_IDLE;
            ret_eb <= S_IDLE; ret_aa <= S_IDLE; ret_rc <= S_IDLE; ret_re <= S_IDLE; ret_st <= S_IDLE;
            ret_ap <= S_IDLE; ret_pb <= S_IDLE; ret_ag <= S_IDLE;
            for (int i = 0; i < NB; i++) begin
                b_used[i] <= 1'b0; b_started[i] <= 1'b0; b_done[i] <= 1'b0; b_aborted[i] <= 1'b0;
                b_strobed[i] <= 1'b0; b_dir[i] <= 1'b0; b_mask[i] <= '0; b_preset[i] <= NO_PRESET; b_id[i] <= '0;
                b_len[i] <= '0; b_rate[i] <= '0; b_start[i] <= '0; b_end[i] <= '0; b_delay[i] <= '0;
                b_deadline[i] <= '0;
            end
            for (int k = 0; k < NH; k++) begin
                h_used[k] <= 1'b0; h_fill[k] <= 1'b0; h_rel[k] <= 1'b0; h_chan[k] <= '0; h_flags[k] <= '0;
                h_count[k] <= '0; h_peak[k] <= '0; h_id[k] <= '0; h_seq[k] <= '0; h_first[k] <= '0;
                h_release[k] <= '0; h_trim[k] <= 1'b0; h_base[k] <= '0; h_rate[k] <= '0;
            end
            for (int p = 0; p < NP; p++) begin
                p_valid[p] <= 1'b0; p_carrier[p] <= '0; p_rate[p] <= '0; p_bw[p] <= '0; p_gain[p] <= '0;
            end
            for (int t = 0; t < NT; t++) begin
                t_used[t] <= 1'b0; t_preset[t] <= '0; t_at[t] <= '0;
            end
            for (int c = 0; c < NC; c++) begin
                rx_gain[c] <= '0;
                for (int d = 0; d < 2; d++) begin
                    res_until[d][c] <= '0;
                    last_state[d][c] <= STATE_IDLE;
                end
            end
            for (int d = 0; d < 2; d++) begin
                has_last[d] <= 1'b0;
                last_end[d] <= '0;
            end
            cur_carrier <= '0; cur_rate <= DEFAULT_RATE; cur_bw <= '0; cur_gain <= '0;
            settled_q <= '0; lock_mask_q <= '0; silenced_q <= 1'b0;
            reset_pending_q <= 1'b0; reset_mask_q <= '0; reset_done_q <= '0;
            next_strobe_q <= '0; last_strobe_q <= '0; last_start_q <= '0;
            has_last_strobe_q <= 1'b0; has_last_start_q <= 1'b0;
            c_started <= '0; c_done <= '0; c_late <= '0; c_txb <= '0; c_rxb <= '0; c_under <= '0; c_over <= '0;
            c_disc <= '0; c_strobes <= '0; c_stimeouts <= '0; c_policy <= '0; c_agc <= '0; c_badcmd <= '0;
            chan_states_q <= '0; tx_state_q <= STATE_IDLE; rx_state_q <= STATE_IDLE;
            pkt_len_q <= 9'd256;
            now_q <= '0; op_q <= '0; len_q <= '0; args_q <= '0;
            rep_valid_q <= 1'b0; rep_op_q <= '0; rep_len_q <= '0; rep_data_q <= '0;
            ev_pend <= 1'b0; er_pend <= 1'b0; gn_pend <= 1'b0; ev_msg <= '0; er_msg <= '0; gn_msg <= '0;
            dv_start <= 1'b0; dv_a <= '0; dv_b <= '0;
            busy_cmd <= 1'b0; bi <= '0; t_start <= '0; t_end <= '0; t_eff <= '0; t_rate <= '0;
            t_status <= '0; t_ack_when <= '0; tq_carrier <= '0; tq_bw <= '0; tq_gain <= '0;
            t_neg <= 1'b0;
            eb_i <= '0; eb_at <= '0; eb_abort <= 1'b0; aa_dir <= '0; aa_mask <= '0; aa_i <= '0;
            rc_dir <= '0; rc_mask <= '0; rc_until <= '0; re_code <= '0; re_id <= '0; re_dir <= 1'b0; re_mask <= '0;
            sb_mask <= '0; sb_t <= '0; sb_s <= '0; sb_e <= '0; sb_i <= '0; sb_n <= '0;
            ap_p <= '0; ap_eff <= '0; ap_ch <= '0; pb_i <= '0;
            ag_ch <= '0; ag_peak <= '0; ag_at <= '0; ag_m <= '0; ag_k <= '0; ag_frac <= '0; ag_n <= '0; ag_neg <= 1'b0;
            sv_i <= '0; sv_j <= '0; sv_t <= '0;
            tx_slot <= '0; tx_slot_ok <= 1'b0; tx_beats <= '0; tx_air <= '0; tx_peak <= '0;
            in_st <= IN_IDLE; in_beat <= '0; in_hdr <= '0; in_slot <= '0; in_slot_ok <= 1'b0; in_peak <= '0;
            eg_busy <= 1'b0; eg_slot <= '0; eg_beat <= '0; eg_hdr <= '0;
            eg_wait <= 1'b0; eg_len <= 9'd256; eg_off <= '0; eg_cnt <= '0;
            ed_start <= 1'b0; ed_a <= '0; ed_b <= '0;
            pk_act <= 1'b0; pk_rv <= 1'b0; pk_slot <= '0; pk_w <= '0; pk_n <= '0; pk_peak <= '0; pk_ret <= S_IDLE;
        end else begin
            dv_start <= 1'b0;
            if (ev_pend && ev_rdy) ev_pend <= 1'b0;
            if (er_pend && er_rdy) er_pend <= 1'b0;
            if (gn_pend && gn_rdy) gn_pend <= 1'b0;
            if (rep_valid_q && rep_ready) rep_valid_q <= 1'b0;

            // ---- tx0 ingest
            if (in_fire) begin
                if (in_st == IN_IDLE) begin
                    // first beat: reserve a hold slot
                    in_slot    <= free_hold[4:0];
                    in_slot_ok <= free_hold[5];
                    if (free_hold[5]) h_fill[free_hold[4:0]] <= 1'b1;
                    in_hdr     <= {192'd0, s_tx0_tdata};
                    in_beat    <= 9'd1;
                    in_peak    <= '0;
                end else begin
                    if (in_beat < 9'(HDR_WORDS)) in_hdr[32*in_beat[2:0] +: 32] <= s_tx0_tdata;
                    if (in_beat != 9'h1FF) in_beat <= in_beat + 9'd1;
                    if (in_sample && word_peak > in_peak) in_peak <= word_peak;
                end
                in_st <= s_tx0_tlast ? IN_WAIT : IN_RX;
            end

            // ---- rx0 egress: the packets of the released block
            ed_start <= 1'b0;
            if (eg_fire) eg_beat <= eg_beat + 9'd1;
            if (eg_done) begin
                eg_beat <= '0;
                if ({7'd0, eg_off} + {7'd0, eg_len} >= h_count[eg_slot]) begin   // the block's last packet
                    eg_busy <= 1'b0;
                    h_used[eg_slot] <= 1'b0;
                    h_rel[eg_slot]  <= 1'b0;
                end else begin                                                  // the next packet
                    eg_off   <= eg_off + eg_len;
                    eg_wait  <= 1'b1;
                    ed_start <= 1'b1;
                    ed_a     <= (h_first[eg_slot] + {55'd0, eg_off + eg_len}) * NS_PER_S;
                    ed_b     <= h_rate[eg_slot];
                end
            end
            if (eg_wait && ed_done) begin
                logic [15:0] rest;
                logic        last;
                rest = h_count[eg_slot] - {7'd0, eg_off};
                last = {7'd0, eg_len} >= rest;
                eg_cnt  <= last ? rest : {7'd0, eg_len};
                eg_hdr  <= {last ? rest : {7'd0, eg_len}, h_base[eg_slot] + (h_rate[eg_slot] == 32'd0 ? 64'd0 : ed_q),
                            h_first[eg_slot] + {55'd0, eg_off}, h_seq[eg_slot], h_id[eg_slot],
                            pkt_flags(h_flags[eg_slot], 1'b0, last), h_chan[eg_slot]};
                eg_wait <= 1'b0;
            end

            // ---- engine
            unique case (st_q)
            S_IDLE: begin
                if (in_st == IN_WAIT) begin
                    now_q      <= time_ns;
                    tx_slot    <= in_slot;
                    tx_slot_ok <= in_slot_ok;
                    tx_beats   <= in_beat;
                    tx_peak    <= in_peak;
                    st_q       <= S_TX0;
                end else if (cmd_valid && cmd_ready) begin
                    now_q    <= time_ns;
                    op_q     <= cmd_op;
                    len_q    <= cmd_len;
                    args_q   <= cmd_args;
                    busy_cmd <= 1'b1;
                    st_q     <= S_CMD;
                end else if (enable) begin
                    now_q <= time_ns;
                    sv_i  <= '0;
                    st_q  <= S_SV0;
                end
            end

            // ================================================================ commands
            S_CMD: begin
                logic [15:0] want;
                unique case (op_q)
                    MBOX_OP_BURST_CREATE:     want = LEN_CREATE;
                    MBOX_OP_BURST_STOP:       want = LEN_STOP;
                    MBOX_OP_TUNING_TUNE:      want = LEN_TUNE;
                    MBOX_OP_TUNING_LOCK_GAIN: want = LEN_LOCK;
                    MBOX_OP_MGMT_RESET:       want = LEN_RESET;
                    MBOX_OP_MGMT_SILENCE:     want = LEN_SILENCE;
                    MBOX_OP_MGMT_STROBE:      want = LEN_STROBE;
                    MBOX_OP_TIME_CALL:        want = LEN_TIME;
                    MBOX_OP_RX_PACKETS_SET_LENGTH: want = LEN_PKT_LEN;
                    default:                  want = 16'hFFFF;
                endcase
                if (want == 16'hFFFF) begin
                    c_badcmd <= c_badcmd + 32'd1;            // unknown op: nothing to answer
                    busy_cmd <= 1'b0;
                    st_q     <= S_IDLE;
                end else if (len_q != want) begin
                    st_q <= S_BADLEN;
                end else begin
                    unique case (op_q)
                        MBOX_OP_BURST_CREATE:     st_q <= S_CR0;
                        MBOX_OP_BURST_STOP:       st_q <= S_SP0;
                        MBOX_OP_TUNING_TUNE:      st_q <= S_TU0;
                        MBOX_OP_TUNING_LOCK_GAIN: begin ap_ch <= '0; st_q <= S_LK0; end
                        MBOX_OP_MGMT_RESET:       st_q <= S_RS0;
                        MBOX_OP_MGMT_SILENCE:     st_q <= S_SI0;
                        MBOX_OP_MGMT_STROBE:      st_q <= S_SB0;
                        MBOX_OP_RX_PACKETS_SET_LENGTH: st_q <= S_PL0;
                        default:                  st_q <= S_TM0;
                    endcase
                end
            end

            S_BADLEN: if (!er_pend) begin
                er_pend <= 1'b1;
                er_msg  <= mk_error(ER_BAD_PARAM, 8'd0, 32'd0, now_q, {48'd0, len_q});
                c_badcmd <= c_badcmd + 32'd1;
                st_q    <= S_BADLEN_REP;
            end
            S_BADLEN_REP: begin
                rep_data_q <= '0;
                unique case (op_q)
                    MBOX_OP_BURST_CREATE, MBOX_OP_BURST_STOP: begin
                        rep_valid_q <= 1'b1;
                        rep_op_q    <= op_q == MBOX_OP_BURST_CREATE ? MBOX_REP_BURST_CREATE_REPLY : MBOX_REP_BURST_STOP_REPLY;
                        rep_len_q   <= 16'd16;
                        rep_data_q  <= {160'd0, 64'd0, ST_BAD_PARAM, 32'd0};
                    end
                    MBOX_OP_TUNING_TUNE: begin
                        rep_valid_q <= 1'b1;
                        rep_op_q    <= MBOX_REP_TUNING_TUNE_REPLY;
                        rep_len_q   <= 16'd34;
                        rep_data_q  <= {16'd0, 64'd0, 32'd0, 32'd0, 32'd0, 64'd0, ST_BAD_PARAM, 16'd0};
                    end
                    MBOX_OP_TIME_CALL: begin
                        rep_valid_q <= 1'b1;
                        rep_op_q    <= MBOX_REP_TIME_CALL_REPLY;
                        rep_len_q   <= 16'd14;
                        rep_data_q  <= {176'd0, 8'd0, TIME_UNC_NS, 64'd0, 8'd0};
                    end
                    MBOX_OP_RX_PACKETS_SET_LENGTH: begin   // status -1, the length in force
                        rep_valid_q <= 1'b1;
                        rep_op_q    <= MBOX_REP_RX_PACKETS_SET_LENGTH_REPLY;
                        rep_len_q   <= 16'd8;
                        rep_data_q  <= {224'd0, 23'd0, pkt_len_q, ST_BAD_PARAM};
                    end
                    default: ;
                endcase
                busy_cmd <= 1'b0;
                st_q     <= S_IDLE;
            end

            // ---- burst.create
            S_CR0: if (!er_pend) begin
                logic       live;
                logic       bad;
                live = burst_live(cr_id);
                bad  = cr_dir > 8'd1 || cr_when > 8'd3 || cr_mask == 8'd0 ||
                       (cr_mask & ~(cr_dir[0] ? all_rx : all_tx)) != 8'd0 ||
                       (cr_preset != NO_PRESET && (cr_preset >= 16'(NP) || !p_valid[cr_preset[2:0]])) || live;
                t_ack_when <= '0;
                if (bad) begin
                    er_pend  <= 1'b1;
                    er_msg   <= mk_error(ER_BAD_PARAM, cr_mask, cr_id, now_q, 64'd0);
                    t_status <= ST_BAD_PARAM;
                    st_q     <= S_CR_ACK;
                end else if (resetting(cr_dir[0], cr_mask, now_q)) begin
                    er_pend  <= 1'b1;
                    er_msg   <= mk_error(ER_BUSY, cr_mask, cr_id, now_q, 64'd0);
                    t_status <= ST_BUSY;
                    st_q     <= S_CR_ACK;
                end else if (!cr_dir[0] && silenced_q) begin
                    er_pend  <= 1'b1;
                    er_msg   <= mk_error(ER_SILENCED, cr_mask, cr_id, now_q, 64'd0);
                    t_status <= ST_SILENCED;
                    st_q     <= S_CR_ACK;
                end else begin
                    t_rate <= cr_preset != NO_PRESET ? p_rate[cr_preset[2:0]] : cur_rate;
                    unique case (cr_when)
                        8'd3: st_q <= S_CR_STROBED;
                        8'd0: begin t_start <= now_q + {32'd0, prop_min_lead_time_ns}; st_q <= S_CR_LATE; end
                        8'd1: begin
                            if (has_last[cr_dir[0]] && last_end[cr_dir[0]] == OPEN_END) begin
                                er_pend  <= 1'b1;
                                er_msg   <= mk_error(ER_OVERLAP, cr_mask, cr_id, now_q, 64'd0);
                                t_status <= ST_OVERLAP;
                                st_q     <= S_CR_ACK;
                            end else begin
                                t_start <= (has_last[cr_dir[0]] ? last_end[cr_dir[0]]
                                                                : now_q + {32'd0, prop_min_lead_time_ns}) + cr_delay;
                                st_q    <= S_CR_LATE;
                            end
                        end
                        default: begin t_start <= cr_start; st_q <= S_CR_LATE; end
                    endcase
                end
            end
            S_CR_STROBED: begin
                if (!ns[4]) begin
                    t_status <= ST_NO_ROOM;
                end else begin
                    b_used[ns[3:0]] <= 1'b1; b_started[ns[3:0]] <= 1'b0; b_done[ns[3:0]] <= 1'b0;
                    b_aborted[ns[3:0]] <= 1'b0; b_strobed[ns[3:0]] <= 1'b1;
                    b_id[ns[3:0]] <= cr_id; b_dir[ns[3:0]] <= cr_dir[0]; b_mask[ns[3:0]] <= cr_mask;
                    b_preset[ns[3:0]] <= cr_preset; b_rate[ns[3:0]] <= t_rate; b_len[ns[3:0]] <= cr_len;
                    b_delay[ns[3:0]] <= cr_delay; b_start[ns[3:0]] <= OPEN_END; b_end[ns[3:0]] <= OPEN_END;
                    b_deadline[ns[3:0]] <= now_q + {32'd0, prop_strobe_timeout_ns};
                    t_status <= ST_OK;
                end
                st_q <= S_CR_ACK;
            end
            S_CR_LATE: if (!er_pend) begin
                logic [63:0] earliest;
                earliest = now_q + {32'd0, prop_min_lead_time_ns};
                if (t_start < earliest) begin
                    c_late     <= c_late + 32'd1;
                    er_pend    <= 1'b1;
                    er_msg     <= mk_error(ER_LATE_START, cr_mask, cr_id, now_q, earliest - t_start);
                    t_status   <= ST_LATE;
                    t_ack_when <= t_start;
                    st_q       <= S_CR_ACK;
                end else if (cr_len == 32'd0) begin
                    t_end <= OPEN_END;
                    st_q  <= S_CR_OVL;
                end else begin
                    dv_start <= 1'b1;
                    dv_a     <= {32'd0, cr_len} * NS_PER_S;
                    dv_b     <= t_rate;
                    st_q     <= S_CR_DIV;
                end
            end
            S_CR_DIV: if (dv_done) begin
                t_end <= t_start + (t_rate == 32'd0 ? 64'd0 : dv_q);
                st_q  <= S_CR_OVL;
            end
            S_CR_OVL: if (!er_pend) begin
                logic [4:0] other;
                other      = overlapping(cr_dir[0], cr_mask, t_start, t_end);
                t_ack_when <= t_start;
                if (other[4]) begin
                    er_pend  <= 1'b1;
                    er_msg   <= mk_error(ER_OVERLAP, cr_mask, cr_id, now_q, {32'd0, b_id[other[3:0]]});
                    t_status <= ST_OVERLAP;
                end else if (!ns[4]) begin
                    t_status <= ST_NO_ROOM;
                end else begin
                    b_used[ns[3:0]] <= 1'b1; b_started[ns[3:0]] <= 1'b0; b_done[ns[3:0]] <= 1'b0;
                    b_aborted[ns[3:0]] <= 1'b0; b_strobed[ns[3:0]] <= 1'b0;
                    b_id[ns[3:0]] <= cr_id; b_dir[ns[3:0]] <= cr_dir[0]; b_mask[ns[3:0]] <= cr_mask;
                    b_preset[ns[3:0]] <= cr_preset; b_rate[ns[3:0]] <= t_rate; b_len[ns[3:0]] <= cr_len;
                    b_delay[ns[3:0]] <= '0; b_start[ns[3:0]] <= t_start; b_end[ns[3:0]] <= t_end;
                    b_deadline[ns[3:0]] <= '0;
                    has_last[cr_dir[0]] <= 1'b1;
                    last_end[cr_dir[0]] <= t_end;
                    t_status <= ST_OK;
                end
                st_q <= S_CR_ACK;
            end
            S_CR_ACK: begin
                rep_valid_q <= 1'b1;
                rep_op_q    <= MBOX_REP_BURST_CREATE_REPLY;
                rep_len_q   <= 16'd16;
                rep_data_q  <= {160'd0, t_ack_when, t_status, cr_id};
                ret_pb      <= S_IDLE;
                st_q        <= S_PB0;
            end

            // ---- burst.stop
            S_SP0: if (!er_pend) begin
                logic [4:0] live;
                live = find_burst(sp_id, 1'b1);
                bi   <= live[3:0];
                if (!live[4]) begin
                    er_pend    <= 1'b1;
                    er_msg     <= mk_error(ER_UNKNOWN_BURST, 8'd0, sp_id, now_q, 64'd0);
                    t_status   <= ST_UNKNOWN;
                    t_ack_when <= '0;
                    st_q       <= S_SP_ACK;
                end else if (sp_after == 32'd0 || b_strobed[live[3:0]]) begin
                    eb_i <= live[3:0]; eb_at <= now_q; eb_abort <= 1'b1; ret_eb <= S_SP_ACKB;
                    st_q <= S_EB0;
                end else if (b_len[live[3:0]] == 32'd0 || sp_after < b_len[live[3:0]]) begin
                    b_len[live[3:0]] <= sp_after;
                    dv_start <= 1'b1;
                    dv_a     <= {32'd0, sp_after} * NS_PER_S;
                    dv_b     <= b_rate[live[3:0]];
                    st_q     <= S_SP_DIV;
                end else begin
                    st_q <= S_SP_ACKB;
                end
            end
            S_SP_DIV: if (dv_done) begin
                logic [63:0] e;
                e = b_start[bx] + (b_rate[bx] == 32'd0 ? 64'd0 : dv_q);
                b_end[bx] <= e;
                if (last_end[b_dir[bx]] > e) last_end[b_dir[bx]] <= e;
                // drop_held(id, after): blocks at or after the new end are discarded, one across it trimmed
                begin
                    logic [31:0] dropped;
                    dropped = '0;
                    for (int k = 0; k < NH; k++) begin
                        if (h_used[k] && !h_rel[k] && h_id[k] == b_id[bx]) begin
                            if (h_first[k] >= {32'd0, sp_after}) begin
                                h_used[k] <= 1'b0;
                                dropped = dropped + 32'd1;
                            end else if (h_first[k] + {48'd0, h_count[k]} > {32'd0, sp_after}) begin
                                h_count[k] <= 16'({32'd0, sp_after} - h_first[k]);
                                h_flags[k] <= h_flags[k] | FLAG_END;
                                h_trim[k]  <= 1'b1;   // the AGC level is that of the samples left
                            end
                        end
                    end
                    c_disc <= c_disc + dropped;
                end
                if (e <= now_q) begin
                    eb_i <= bx; eb_at <= now_q; eb_abort <= 1'b0; ret_eb <= S_SP_ACKB;
                    pk_ret <= S_EB0;
                end else begin
                    pk_ret <= S_SP_ACKB;
                end
                st_q <= S_PK0;
            end
            // the peak of every trimmed block, over the samples it keeps (the C model levels the
            // block it releases); one word per cycle from the sample memory
            S_PK0: begin
                if (!trim_hold[5]) begin
                    st_q <= pk_ret;
                end else if (!eg_busy) begin
                    pk_act  <= 1'b1;
                    pk_slot <= trim_hold[4:0];
                    pk_n    <= h_count[trim_hold[4:0]];
                    pk_w    <= '0;
                    pk_rv   <= 1'b0;
                    pk_peak <= '0;
                    st_q    <= S_PK1;
                end
            end
            S_PK1: begin
                logic [15:0] pk;
                pk = pk_peak;
                if (pk_rv && word_peak_of(mem_rdata) > pk) pk = word_peak_of(mem_rdata);
                pk_peak <= pk;
                if ({7'd0, pk_w} < pk_n) begin
                    pk_w  <= pk_w + 9'd1;
                    pk_rv <= 1'b1;
                end else if (pk_rv) begin
                    pk_rv <= 1'b0;
                end else begin
                    h_peak[pk_slot] <= pk;
                    h_trim[pk_slot] <= 1'b0;
                    pk_act <= 1'b0;
                    st_q   <= S_PK0;
                end
            end
            S_SP_ACKB: begin
                t_status   <= ST_OK;
                t_ack_when <= b_end[bx];
                st_q       <= S_SP_ACK;
            end
            S_SP_ACK: begin
                rep_valid_q <= 1'b1;
                rep_op_q    <= MBOX_REP_BURST_STOP_REPLY;
                rep_len_q   <= 16'd16;
                rep_data_q  <= {160'd0, t_ack_when, t_status, sp_id};
                ret_pb      <= S_IDLE;
                st_q        <= S_PB0;
            end

            // ---- tuning.tune
            S_TU0: if (!er_pend) begin
                tq_carrier <= '0; tq_gain <= '0; tq_bw <= '0; t_eff <= '0;
                if (tu_preset >= 16'(NP) || tu_mask == 8'd0 || tu_mask > 8'd15 || tu_apply > 8'd2 || tu_rate == 32'd0) begin
                    er_pend  <= 1'b1;            // outside the declared field ranges
                    er_msg   <= mk_error(ER_BAD_PARAM, tu_mask, 32'd0, now_q, 64'd0);
                    t_status <= ST_BAD_PARAM;
                    st_q     <= S_TU_ACK;
                end else if (tu_rate > MAX_RATE_HZ ||
                    tu_carrier < MIN_CARRIER_HZ || tu_carrier > MAX_CARRIER_HZ) begin
                    er_pend  <= 1'b1;
                    er_msg   <= mk_error(ER_BAD_PARAM, tu_mask, 32'd0, now_q, {48'd0, tu_preset});
                    t_status <= ST_BAD_PARAM;
                    st_q     <= S_TU_ACK;
                end else if (tu_apply == 8'd1 && tu_at < now_q) begin
                    c_late   <= c_late + 32'd1;
                    er_pend  <= 1'b1;
                    er_msg   <= mk_error(ER_LATE_TUNING, tu_mask, 32'd0, now_q, now_q - tu_at);
                    t_status <= ST_LATE;
                    st_q     <= S_TU_ACK;
                end else begin
                    t_status <= ST_OK;
                    dv_start <= 1'b1;
                    dv_a     <= tu_carrier + 64'd500;
                    dv_b     <= 32'd1000;
                    st_q     <= S_TU1;
                end
            end
            S_TU1: if (dv_done) begin
                logic signed [31:0] g, t;
                tq_carrier <= dv_q * 64'd1000;
                g = $signed(tu_gain);
                if (g < MIN_GAIN_MDB) g = MIN_GAIN_MDB;
                if (g > MAX_GAIN_MDB) g = MAX_GAIN_MDB;
                t = g >= 0 ? g + 32'sd250 : g - 32'sd250;
                t_neg    <= t < 0;
                dv_start <= 1'b1;
                dv_a     <= {32'd0, t < 0 ? 32'(-t) : 32'(t)};
                dv_b     <= 32'd500;
                st_q     <= S_TU2;
            end
            S_TU2: if (dv_done) begin
                logic signed [31:0] q;
                q = $signed(32'(dv_q)) * 32'sd500;
                if (t_neg) q = -q;
                if (q > MAX_GAIN_MDB) q = q - 32'sd500;
                if (q < MIN_GAIN_MDB) q = q + 32'sd500;
                tq_gain  <= q;
                dv_start <= 1'b1;
                dv_a     <= {32'd0, tu_bw} + 64'd500;
                dv_b     <= 32'd1000;
                st_q     <= S_TU3;
            end
            S_TU3: if (dv_done) begin
                logic [31:0] bw;
                bw = 32'(dv_q * 64'd1000);
                tq_bw <= bw;
                p_valid[tu_preset[2:0]]   <= 1'b1;
                p_carrier[tu_preset[2:0]] <= tq_carrier;
                p_gain[tu_preset[2:0]]    <= tq_gain;
                p_rate[tu_preset[2:0]]    <= tu_rate;
                p_bw[tu_preset[2:0]]      <= bw;
                if (tu_apply == 8'd0) begin
                    t_eff  <= now_q + {32'd0, TUNING_NS};
                    ap_p   <= tu_preset[2:0];
                    ap_eff <= now_q + {32'd0, TUNING_NS};
                    ret_ap <= S_TU_ACK;
                    st_q   <= S_AP0;                 // presets are written in this cycle: AP0 reads them next
                end else if (tu_apply == 8'd1) begin
                    logic placed;
                    placed = 1'b0;
                    for (int t = 0; t < NT; t++) begin
                        if (!placed && !t_used[t]) begin
                            placed = 1'b1;
                            t_used[t]   <= 1'b1;
                            t_preset[t] <= tu_preset[2:0];
                            t_at[t]     <= tu_at;
                        end
                    end
                    if (placed) t_eff <= tu_at + {32'd0, TUNING_NS};
                    else        t_status <= ST_NO_ROOM;
                    st_q <= S_TU_ACK;
                end else begin
                    st_q <= S_TU_ACK;
                end
            end
            S_TU_ACK: begin
                rep_valid_q <= 1'b1;
                rep_op_q    <= MBOX_REP_TUNING_TUNE_REPLY;
                rep_len_q   <= 16'd34;
                rep_data_q  <= {16'd0, t_eff, tq_bw, t_status == ST_OK || t_status == ST_NO_ROOM ? tu_rate : 32'd0,
                                tq_gain, tq_carrier, t_status, tu_preset};
                ret_pb      <= S_IDLE;
                st_q        <= S_PB0;
            end

            // ---- tuning.lock_gain
            S_LK0: begin
                if (args_q[7:0] > 8'd15) begin   // channel_mask outside its declared range
                    if (!er_pend) begin
                        er_pend  <= 1'b1;
                        er_msg   <= mk_error(ER_BAD_PARAM, args_q[7:0], 32'd0, now_q, 64'd0);
                        busy_cmd <= 1'b0;
                        st_q     <= S_IDLE;
                    end
                end else if (ap_ch >= rx_n) begin
                    busy_cmd <= 1'b0;
                    st_q     <= S_IDLE;
                end else if (!args_q[{6'd0, ap_ch}]) begin
                    ap_ch <= ap_ch + 3'd1;
                end else if (!gn_pend) begin
                    logic lk;
                    lk = args_q[15:8] != 8'd0;
                    lock_mask_q[ap_ch[1:0]] <= lk;
                    gn_pend <= 1'b1;
                    gn_msg  <= mk_gain({6'd0, ap_ch[1:0]}, rx_gain[ap_ch[1:0]], now_q, lk);
                    ap_ch   <= ap_ch + 3'd1;
                end
            end

            // ---- mgmt.reset
            S_RS0: begin
                rc_dir  <= 2'd2;
                rc_mask <= all_tx | all_rx;
                ret_rc  <= S_RS1;
                st_q    <= S_RC0;
            end
            S_RS1: begin
                logic [31:0] dropped;
                dropped = '0;
                for (int k = 0; k < NH; k++) begin
                    if (h_used[k] && !h_rel[k]) begin
                        h_used[k] <= 1'b0;
                        dropped = dropped + 32'd1;
                    end
                end
                c_disc <= c_disc + dropped;
                for (int t = 0; t < NT; t++) t_used[t] <= 1'b0;
                has_last[0] <= 1'b0;
                has_last[1] <= 1'b0;
                ret_pb <= S_IDLE;
                st_q   <= S_PB0;
            end

            // ---- mgmt.silence
            S_SI0: begin
                if (args_q[7:0] != 8'd0 && !silenced_q) begin
                    silenced_q <= 1'b1;
                    aa_dir <= 2'd0; aa_mask <= 8'hFF; aa_i <= '0; ret_aa <= S_SI1;
                    st_q   <= S_AA0;
                end else if (args_q[7:0] == 8'd0 && silenced_q) begin
                    silenced_q <= 1'b0;
                    st_q       <= S_SI1;
                end else begin
                    ret_pb <= S_IDLE;
                    st_q   <= S_PB0;
                end
            end
            S_SI1: if (!ev_pend) begin
                ev_pend <= 1'b1;
                ev_msg  <= mk_event(silenced_q ? EV_SILENCE_ON : EV_SILENCE_OFF, all_tx, 32'd0, now_q, 8'd0, 8'd0);
                ret_pb  <= S_IDLE;
                st_q    <= S_PB0;
            end

            // ---- mgmt.strobe
            S_SB0: if (!er_pend) begin
                logic [63:0] t;
                logic [7:0]  m;
                t = args_q[71:8] == 64'd0 ? now_q : args_q[71:8];
                m = args_q[7:0] == 8'd0 ? 8'hFF : args_q[7:0];
                if (args_q[7:0] > 8'd15) begin   // channel_mask outside its declared range
                    er_pend  <= 1'b1;
                    er_msg   <= mk_error(ER_BAD_PARAM, args_q[7:0], 32'd0, now_q, 64'd0);
                    busy_cmd <= 1'b0;
                    st_q     <= S_IDLE;
                end else if (t > now_q) begin
                    er_pend <= 1'b1;
                    er_msg  <= mk_error(ER_BAD_PARAM, m, 32'd0, now_q, t - now_q);
                    ret_pb  <= S_IDLE;
                    st_q    <= S_PB0;
                end else begin
                    sb_mask <= m; sb_t <= t; ret_st <= S_SB1;
                    st_q    <= S_ST0;
                end
            end
            S_SB1: if (!ev_pend) begin
                ev_pend <= 1'b1;
                ev_msg  <= mk_event(EV_STROBE, sb_mask, 32'd0, sb_t, 8'd0, 8'd0);
                ret_pb  <= S_IDLE;
                st_q    <= S_PB0;
            end

            // ---- time.call
            S_TM0: if (!er_pend) begin
                logic [7:0]  which;
                logic [63:0] t;
                logic        valid;
                which = args_q[7:0];
                t = '0; valid = 1'b0;
                if (which == 8'd0) begin
                    t = now_q; valid = 1'b1;
                end else if (which == 8'd1 && has_last_start_q) begin
                    t = last_start_q; valid = 1'b1;
                end else if (which == 8'd2 && has_last_strobe_q) begin
                    t = last_strobe_q; valid = 1'b1;
                end else if (which > 8'd2) begin
                    er_pend <= 1'b1;            // outside the declared range: error 8, valid false
                    er_msg  <= mk_error(ER_BAD_PARAM, 8'd0, 32'd0, now_q, 64'd0);
                end
                rep_valid_q <= 1'b1;
                rep_op_q    <= MBOX_REP_TIME_CALL_REPLY;
                rep_len_q   <= 16'd14;
                rep_data_q  <= {176'd0, 7'd0, valid, TIME_UNC_NS, t, which};
                busy_cmd    <= 1'b0;
                st_q        <= S_IDLE;
            end

            // ---- rx_packets.set_length: 1..256, else error 8 (detail 0) and status -1; the reply
            // carries the length in force. Released blocks take it from the next release on.
            S_PL0: if (!er_pend) begin
                if (args_q[31:0] == 32'd0 || args_q[31:0] > 32'd256) begin
                    er_pend  <= 1'b1;
                    er_msg   <= mk_error(ER_BAD_PARAM, 8'd0, 32'd0, now_q, 64'd0);
                    t_status <= ST_BAD_PARAM;
                end else begin
                    pkt_len_q <= args_q[8:0];
                    t_status  <= ST_OK;
                end
                st_q <= S_PL_ACK;
            end
            S_PL_ACK: begin
                rep_valid_q <= 1'b1;
                rep_op_q    <= MBOX_REP_RX_PACKETS_SET_LENGTH_REPLY;
                rep_len_q   <= 16'd8;
                rep_data_q  <= {224'd0, 23'd0, pkt_len_q, t_status};
                ret_pb      <= S_IDLE;
                st_q        <= S_PB0;
            end

            // ================================================================ a transmit block
            S_TX0: if (!er_pend) begin
                logic [4:0] b;
                logic [7:0] chm;
                b   = find_burst(hd_id, 1'b0);
                chm = hd_chan < 8'd8 ? 8'(1 << hd_chan[2:0]) : 8'd0;
                bi  <= b[3:0];
                if (tx_beats != 9'(BLK_WORDS) || hd_chan > 8'd3 || hd_count == 16'd0 || hd_count > 16'd256) begin
                    // a packet that is not one XcvrSampleBlock, or fields outside their declared
                    // ranges (the generated receive shim's check): error 8, detail 0
                    c_disc  <= c_disc + 32'd1;
                    er_pend <= 1'b1;
                    er_msg  <= mk_error(ER_BAD_PARAM, chm, hd_id, now_q, 64'd0);
                    st_q    <= S_TXD;
                end else if (silenced_q) begin
                    c_disc  <= c_disc + 32'd1;
                    er_pend <= 1'b1;
                    er_msg  <= mk_error(ER_SILENCED, chm, hd_id, now_q, 64'd1);
                    st_q    <= S_TXD;
                end else if (!b[4] || b_dir[b[3:0]] != 1'b0 || b_aborted[b[3:0]] || b_strobed[b[3:0]]) begin
                    c_disc  <= c_disc + 32'd1;
                    er_pend <= 1'b1;
                    er_msg  <= mk_error(ER_UNKNOWN_BURST, chm, hd_id, now_q, 64'd0);
                    st_q    <= S_TXD;
                end else if (hd_first > 64'hFFFF_FFFF || {5'd0, tx_n} <= hd_chan || (b_mask[b[3:0]] & chm) == 8'd0 ||
                             (b_len[b[3:0]] != 32'd0 && hd_first + {48'd0, hd_count} > {32'd0, b_len[b[3:0]]})) begin
                    c_disc  <= c_disc + 32'd1;
                    er_pend <= 1'b1;
                    er_msg  <= mk_error(ER_BAD_PARAM, chm, hd_id, now_q, {48'd0, hd_count});
                    st_q    <= S_TXD;
                end else if (b_rate[b[3:0]] == 32'd0) begin
                    tx_air <= b_start[b[3:0]];
                    st_q   <= S_TX1;
                end else begin
                    dv_start <= 1'b1;
                    dv_a     <= hd_first * NS_PER_S;
                    dv_b     <= b_rate[b[3:0]];
                    st_q     <= S_TX_DIV;
                end
            end
            S_TX_DIV: if (dv_done) begin
                tx_air <= b_start[bx] + dv_q;
                st_q   <= S_TX1;
            end
            S_TX1: if (!er_pend) begin
                logic [7:0] chm;
                chm = 8'(1 << hd_chan[2:0]);
                if (tx_air < now_q) begin
                    c_under <= c_under + 32'd1;
                    er_pend <= 1'b1;
                    er_msg  <= mk_error(ER_UNDERFLOW, chm, hd_id, now_q, now_q - tx_air);
                    re_code <= ER_UNDERFLOW; re_id <= hd_id; re_dir <= 1'b0; re_mask <= b_mask[bx];
                    ret_re  <= S_TXD;
                    st_q    <= S_RE0;
                end else if (!tx_slot_ok) begin
                    c_over  <= c_over + 32'd1;
                    er_pend <= 1'b1;
                    er_msg  <= mk_error(ER_OVERFLOW, chm, hd_id, now_q, 64'(NH));
                    re_code <= ER_OVERFLOW; re_id <= hd_id; re_dir <= 1'b0; re_mask <= b_mask[bx];
                    ret_re  <= S_TXD;
                    st_q    <= S_RE0;
                end else begin
                    st_q <= S_TXS;
                end
            end
            S_TXS: begin
                h_used[tx_slot]    <= 1'b1;
                h_fill[tx_slot]    <= 1'b0;
                h_chan[tx_slot]    <= hd_chan;
                h_id[tx_slot]      <= hd_id;
                h_seq[tx_slot]     <= hd_seq;
                h_first[tx_slot]   <= hd_first;
                h_count[tx_slot]   <= hd_count;
                h_peak[tx_slot]    <= tx_peak;
                h_trim[tx_slot]    <= 1'b0;
                h_release[tx_slot] <= tx_air + {32'd0, prop_loopback_delay_ns};
                h_base[tx_slot]    <= b_start[bx] + {32'd0, prop_loopback_delay_ns};
                h_rate[tx_slot]    <= b_rate[bx];
                h_flags[tx_slot]   <= (hd_flags & (FLAG_START | FLAG_END)) |
                                      (hd_first == 64'd0 ? FLAG_START : 8'd0) |
                                      ((b_len[bx] != 32'd0 && hd_first + {48'd0, hd_count} == {32'd0, b_len[bx]})
                                           ? FLAG_END : 8'd0);
                in_st  <= IN_IDLE;
                ret_pb <= S_IDLE;
                st_q   <= S_PB0;
            end
            S_TXD: begin
                if (tx_slot_ok) h_fill[tx_slot] <= 1'b0;
                in_st  <= IN_IDLE;
                ret_pb <= S_IDLE;
                st_q   <= S_PB0;
            end

            // ================================================================ service: time moves forward
            S_SV0: if (!ev_pend) begin
                if (reset_pending_q && now_q >= reset_done_q) begin
                    reset_pending_q <= 1'b0;
                    ev_pend <= 1'b1;
                    ev_msg  <= mk_event(EV_RESET, reset_mask_q, 32'd0, reset_done_q, 8'd0, 8'd0);
                    reset_mask_q <= '0;
                end
                st_q <= S_SV1;
            end
            S_SV1: begin
                if (prop_strobe_period_ns == 32'd0) begin
                    next_strobe_q <= '0;
                    st_q <= S_SV2;
                end else if (next_strobe_q == 64'd0) begin
                    dv_start <= 1'b1; dv_a <= now_q; dv_b <= prop_strobe_period_ns;
                    st_q <= S_SV1A;
                end else if (now_q >= next_strobe_q) begin
                    dv_start <= 1'b1; dv_a <= now_q - next_strobe_q; dv_b <= prop_strobe_period_ns;
                    st_q <= S_SV1B;
                end else begin
                    st_q <= S_SV2;
                end
                sv_i <= '0;
            end
            S_SV1A: if (dv_done) begin
                next_strobe_q <= (dv_q + 64'd1) * {32'd0, prop_strobe_period_ns};
                st_q <= S_SV2;
            end
            S_SV1B: if (dv_done) begin
                logic [63:0] t;
                t = next_strobe_q + dv_q * {32'd0, prop_strobe_period_ns};
                next_strobe_q <= t + {32'd0, prop_strobe_period_ns};
                sv_t    <= t;
                sb_mask <= 8'hFF; sb_t <= t; ret_st <= S_SV1C;
                st_q    <= S_ST0;
            end
            S_SV1C: if (!ev_pend) begin
                if (sb_n != 5'd0) begin
                    ev_pend <= 1'b1;
                    ev_msg  <= mk_event(EV_STROBE, 8'hFF, 32'd0, sv_t, 8'd0, 8'd0);
                end
                sv_i <= '0;
                st_q <= S_SV2;
            end
            // strobed bursts that waited too long
            S_SV2: begin
                if (sv_i == 5'(NB)) begin
                    sv_j <= '0;
                    st_q <= S_SV3;
                end else if (b_used[sv_i[3:0]] && !b_done[sv_i[3:0]] && b_strobed[sv_i[3:0]] &&
                             now_q >= b_deadline[sv_i[3:0]]) begin
                    if (!er_pend) begin
                        c_stimeouts <= c_stimeouts + 32'd1;
                        er_pend <= 1'b1;
                        er_msg  <= mk_error(ER_STROBE_TIMEOUT, b_mask[sv_i[3:0]], b_id[sv_i[3:0]], b_deadline[sv_i[3:0]],
                                            {32'd0, prop_strobe_timeout_ns});
                        eb_i <= sv_i[3:0]; eb_at <= b_deadline[sv_i[3:0]]; eb_abort <= 1'b1; ret_eb <= S_SV2B;
                        st_q <= S_EB0;
                    end
                end else begin
                    sv_i <= sv_i + 5'd1;
                end
            end
            S_SV2B: begin
                re_code <= ER_STROBE_TIMEOUT; re_id <= b_id[sv_i[3:0]]; re_dir <= b_dir[sv_i[3:0]];
                re_mask <= b_mask[sv_i[3:0]]; ret_re <= S_SV2C;
                st_q    <= S_RE0;
            end
            S_SV2C: begin
                sv_i <= sv_i + 5'd1;
                st_q <= S_SV2;
            end
            // timed tunings
            S_SV3: begin
                if (sv_j == 3'(NT)) begin
                    sv_i <= '0;
                    st_q <= S_SV4;
                end else if (t_used[sv_j[1:0]] && now_q >= t_at[sv_j[1:0]]) begin
                    t_used[sv_j[1:0]] <= 1'b0;
                    ap_p   <= t_preset[sv_j[1:0]];
                    ap_eff <= t_at[sv_j[1:0]] + {32'd0, TUNING_NS};
                    ret_ap <= S_SV3B;
                    st_q   <= S_AP0;
                end else begin
                    sv_j <= sv_j + 3'd1;
                end
            end
            S_SV3B: begin
                sv_j <= sv_j + 3'd1;
                st_q <= S_SV3;
            end
            // burst starts and ends
            S_SV4: begin
                logic [3:0] i;
                i = sv_i[3:0];
                if (sv_i == 5'(NB)) begin
                    st_q <= S_SV5;
                end else if (!b_used[i] || b_done[i] || b_strobed[i]) begin
                    sv_i <= sv_i + 5'd1;
                end else if (!b_started[i] && now_q >= b_start[i]) begin
                    b_started[i]     <= 1'b1;
                    c_started        <= c_started + 32'd1;
                    has_last_start_q <= 1'b1;
                    last_start_q     <= b_start[i];
                    if (b_preset[i] != NO_PRESET && p_valid[b_preset[i][2:0]]) begin
                        ap_p   <= b_preset[i][2:0];
                        ap_eff <= b_start[i];
                        ret_ap <= S_SV4B;
                        st_q   <= S_AP0;
                    end else begin
                        st_q <= S_SV4B;
                    end
                end else begin
                    st_q <= S_SV4C;
                end
            end
            S_SV4B: if (!ev_pend) begin
                logic [3:0] i;
                i = sv_i[3:0];
                ev_pend <= 1'b1;
                ev_msg  <= mk_event(b_dir[i] ? EV_RX_STARTED : EV_TX_STARTED, b_mask[i], b_id[i], b_start[i], 8'd0, 8'd0);
                st_q    <= S_SV4C;
            end
            S_SV4C: begin
                logic [3:0] i;
                i = sv_i[3:0];
                if (b_started[i] && !b_done[i] && b_end[i] != OPEN_END && now_q >= b_end[i]) begin
                    eb_i <= i; eb_at <= b_end[i]; eb_abort <= 1'b0; ret_eb <= S_SV4D;
                    st_q <= S_EB0;
                end else begin
                    st_q <= S_SV4D;
                end
            end
            S_SV4D: begin
                sv_i <= sv_i + 5'd1;
                st_q <= S_SV4;
            end
            // release the earliest due block
            S_SV5: begin
                if (!due_hold[5] || eg_busy) begin
                    st_q <= S_SV6;
                end else begin
                    logic [4:0] k;
                    k = due_hold[4:0];
                    c_txb <= c_txb + 32'd1;
                    if ({5'd0, rx_n} <= h_chan[k]) begin
                        h_used[k] <= 1'b0;               // no receive peer: on air, not returned
                    end else begin
                        logic last;
                        last     = {7'd0, pkt_len_q} >= h_count[k];   // the length is latched here
                        h_rel[k] <= 1'b1;
                        eg_busy  <= 1'b1;
                        eg_wait  <= 1'b0;
                        eg_slot  <= k;
                        eg_beat  <= '0;
                        eg_len   <= pkt_len_q;
                        eg_off   <= '0;
                        eg_cnt   <= last ? h_count[k] : {7'd0, pkt_len_q};
                        eg_hdr   <= {last ? h_count[k] : {7'd0, pkt_len_q}, h_release[k], h_first[k], h_seq[k],
                                     h_id[k], pkt_flags(h_flags[k], 1'b1, last), h_chan[k]};
                        c_rxb    <= c_rxb + 32'd1;
                        if (prop_agc_enabled[0] && !lock_mask_q[h_chan[k][1:0]] && h_peak[k] != 16'd0) begin
                            ag_ch   <= h_chan[k][1:0];
                            ag_peak <= h_peak[k];
                            ag_at   <= h_release[k];
                            ret_ag  <= S_SV6;
                            st_q    <= S_AG0;
                        end else begin
                            st_q <= S_SV6;
                        end
                    end
                end
            end
            S_SV6: begin
                ret_pb <= S_IDLE;
                st_q   <= S_PB0;
            end

            // ================================================================ subroutines
            // apply_preset(ap_p, ap_eff)
            S_AP0: if (!ev_pend) begin
                cur_carrier <= p_carrier[ap_p];
                cur_rate    <= p_rate[ap_p];
                cur_bw      <= p_bw[ap_p];
                cur_gain    <= p_gain[ap_p];
                if (ap_eff > settled_q) settled_q <= ap_eff;
                ev_pend <= 1'b1;
                ev_msg  <= mk_event(EV_TUNED, all_tx, 32'd0, ap_eff, 8'd0, 8'd0);
                ap_ch   <= '0;
                st_q    <= S_AP1;
            end
            S_AP1: begin
                if (ap_ch >= rx_n) begin
                    st_q <= ret_ap;
                end else if (!gn_pend) begin
                    logic [31:0] g;
                    g = lock_mask_q[ap_ch[1:0]] ? rx_gain[ap_ch[1:0]] : p_gain[ap_p];
                    rx_gain[ap_ch[1:0]] <= g;
                    gn_pend <= 1'b1;
                    gn_msg  <= mk_gain({6'd0, ap_ch[1:0]}, g, ap_eff, lock_mask_q[ap_ch[1:0]]);
                    ap_ch   <= ap_ch + 3'd1;
                end
            end

            // end_burst(eb_i, eb_at, eb_abort)
            S_EB0: begin
                if (!b_started[eb_i]) begin
                    st_q <= S_EB1;
                end else if (!ev_pend) begin
                    ev_pend <= 1'b1;
                    ev_msg  <= mk_event(b_dir[eb_i] ? EV_RX_STOPPED : EV_TX_STOPPED, b_mask[eb_i], b_id[eb_i], eb_at,
                                        8'd0, 8'd0);
                    st_q    <= S_EB1;
                end
            end
            S_EB1: begin
                b_done[eb_i]    <= 1'b1;
                b_aborted[eb_i] <= eb_abort;
                b_strobed[eb_i] <= 1'b0;
                b_end[eb_i]     <= eb_at;
                if (eb_abort) begin
                    logic [31:0] dropped;
                    dropped = '0;
                    for (int k = 0; k < NH; k++) begin
                        if (h_used[k] && !h_rel[k] && h_id[k] == b_id[eb_i]) begin
                            h_used[k] <= 1'b0;
                            dropped = dropped + 32'd1;
                        end
                    end
                    c_disc <= c_disc + dropped;
                end
                c_done <= c_done + 32'd1;
                if (has_last[b_dir[eb_i]] && last_end[b_dir[eb_i]] > eb_at) last_end[b_dir[eb_i]] <= eb_at;
                st_q <= ret_eb;
            end

            // abort_all(aa_dir, aa_mask) at now_q
            S_AA0: begin
                logic [3:0] i;
                i = aa_i[3:0];
                if (aa_i == 5'(NB)) begin
                    st_q <= ret_aa;
                end else if (b_used[i] && !b_done[i] && (aa_dir == 2'd2 || b_dir[i] == aa_dir[0]) &&
                             (b_mask[i] & aa_mask) != 8'd0) begin
                    eb_i <= i; eb_at <= now_q; eb_abort <= 1'b1; ret_eb <= S_AA1;
                    st_q <= S_EB0;
                end else begin
                    aa_i <= aa_i + 5'd1;
                end
            end
            S_AA1: begin
                aa_i <= aa_i + 5'd1;
                st_q <= S_AA0;
            end

            // reset_channels(rc_dir, rc_mask) at now_q
            S_RC0: begin
                rc_until <= now_q + {32'd0, prop_reset_duration_ns};
                aa_dir <= rc_dir; aa_mask <= rc_mask; aa_i <= '0; ret_aa <= S_RC1;
                st_q   <= S_AA0;
            end
            S_RC1: if (!ev_pend) begin
                for (int d = 0; d < 2; d++) begin
                    if (rc_dir == 2'd2 || rc_dir[0] == d[0]) begin
                        for (int c = 0; c < NC; c++) begin
                            if (rc_mask[c] && rc_until > res_until[d][c]) res_until[d][c] <= rc_until;
                        end
                    end
                end
                if (rc_until == now_q) begin
                    ev_pend <= 1'b1;
                    ev_msg  <= mk_event(EV_RESET, rc_mask, 32'd0, now_q, 8'd0, 8'd0);
                end else begin
                    reset_pending_q <= 1'b1;
                    reset_mask_q    <= reset_mask_q | rc_mask;
                    if (rc_until > reset_done_q) reset_done_q <= rc_until;
                end
                st_q <= ret_rc;
            end

            // react(re_code, re_id, re_dir, re_mask) at now_q: the error reaction policy
            S_RE0: begin
                unique case (policy(re_code))
                    2'd1: begin
                        logic [4:0] live;
                        live = find_burst(re_id, 1'b1);
                        if (live[4]) begin
                            eb_i <= live[3:0]; eb_at <= now_q; eb_abort <= 1'b1; ret_eb <= S_RE1;
                            st_q <= S_EB0;
                        end else begin
                            st_q <= ret_re;
                        end
                    end
                    2'd2: begin
                        rc_dir  <= {1'b0, re_dir};
                        rc_mask <= re_mask == 8'd0 ? 8'h01 : re_mask;
                        ret_rc  <= S_RE1;
                        st_q    <= S_RC0;
                    end
                    default: st_q <= ret_re;
                endcase
            end
            S_RE1: begin
                c_policy <= c_policy + 32'd1;
                st_q     <= ret_re;
            end

            // strobe(sb_mask, sb_t) at now_q: schedules the strobed bursts waiting on the channels
            S_ST0: begin
                c_strobes         <= c_strobes + 32'd1;
                has_last_strobe_q <= 1'b1;
                last_strobe_q     <= sb_t;
                sb_i <= '0;
                sb_n <= '0;
                st_q <= S_ST1;
            end
            S_ST1: begin
                logic [3:0] i;
                i = sb_i[3:0];
                if (sb_i == 5'(NB)) begin
                    st_q <= ret_st;
                end else if (b_used[i] && !b_done[i] && b_strobed[i] && (b_mask[i] & sb_mask) != 8'd0) begin
                    sb_s <= sb_t + b_delay[i];
                    if (b_len[i] == 32'd0 || b_rate[i] == 32'd0) begin
                        sb_e <= b_len[i] == 32'd0 ? OPEN_END : sb_t + b_delay[i];
                        st_q <= S_ST3;
                    end else begin
                        dv_start <= 1'b1;
                        dv_a     <= {32'd0, b_len[i]} * NS_PER_S;
                        dv_b     <= b_rate[i];
                        st_q     <= S_ST2;
                    end
                end else begin
                    sb_i <= sb_i + 5'd1;
                end
            end
            S_ST2: if (dv_done) begin
                sb_e <= sb_s + dv_q;
                st_q <= S_ST3;
            end
            S_ST3: if (!er_pend) begin
                logic [3:0] i;
                logic [4:0] other;
                i = sb_i[3:0];
                other = overlapping(b_dir[i], b_mask[i], sb_s, sb_e);
                if (sb_s < now_q) begin
                    c_late  <= c_late + 32'd1;
                    er_pend <= 1'b1;
                    er_msg  <= mk_error(ER_LATE_START, b_mask[i], b_id[i], now_q, now_q - sb_s);
                    eb_i <= i; eb_at <= now_q; eb_abort <= 1'b1; ret_eb <= S_ST4;
                    st_q <= S_EB0;
                end else if (other[4]) begin
                    er_pend <= 1'b1;
                    er_msg  <= mk_error(ER_OVERLAP, b_mask[i], b_id[i], now_q, {32'd0, b_id[other[3:0]]});
                    eb_i <= i; eb_at <= now_q; eb_abort <= 1'b1; ret_eb <= S_ST4;
                    st_q <= S_EB0;
                end else begin
                    b_strobed[i]       <= 1'b0;
                    b_start[i]         <= sb_s;
                    b_end[i]           <= sb_e;
                    has_last[b_dir[i]] <= 1'b1;
                    last_end[b_dir[i]] <= sb_e;
                    sb_n <= sb_n + 5'd1;
                    st_q <= S_ST4;
                end
            end
            S_ST4: begin
                sb_i <= sb_i + 5'd1;
                st_q <= S_ST1;
            end

            // agc(ag_ch, ag_peak, ag_at): level = 20 log10(peak / 32768) in mdB, as in the C model
            S_AG0: begin
                logic [4:0] n;
                n = msb16(ag_peak);
                ag_n    <= n;
                ag_m    <= {48'd0, ag_peak} << (5'd30 - n);
                ag_frac <= '0;
                ag_k    <= '0;
                st_q    <= S_AG1;
            end
            S_AG1: begin
                if (ag_k == 5'd16) begin
                    if (!gn_pend) begin
                    logic signed [63:0] l2, x;
                    l2 = $signed({43'd0, ag_n, 16'd0}) + $signed({48'd0, ag_frac}) - 64'sd983040;   // - (15 << 16)
                    x  = l2 * 64'sd60206;
                    ag_neg   <= x < 0;
                    dv_start <= 1'b1;
                    dv_a     <= x < 0 ? 64'(-x) : 64'(x);
                    dv_b     <= 32'd655360;
                    st_q     <= S_AG2;
                    end
                end else begin
                    logic [63:0] m2;
                    m2 = (ag_m * ag_m) >> 30;
                    if (m2 >= (64'd2 << 30)) begin
                        ag_m    <= m2 >> 1;
                        ag_frac <= {ag_frac[14:0], 1'b1};
                    end else begin
                        ag_m    <= m2;
                        ag_frac <= {ag_frac[14:0], 1'b0};
                    end
                    ag_k <= ag_k + 5'd1;
                end
            end
            S_AG2: if (dv_done) begin              // the gain queue had room before the division
                logic signed [63:0] level, adc, err, g, step;
                level = ag_neg ? -$signed(dv_q) : $signed(dv_q);
                adc   = level + 64'($signed(rx_gain[ag_ch])) - 64'sd30000;
                err   = 64'($signed(prop_agc_target_mdbfs)) - adc;
                g     = 64'($signed(rx_gain[ag_ch]));
                if (err < 0) begin
                    step = $signed({32'd0, prop_agc_attack_mdb});
                    g = g - (-err < step ? -err : step);
                end else if (err > 0) begin
                    step = $signed({32'd0, prop_agc_decay_mdb});
                    g = g + (err < step ? err : step);
                end
                if (g < longint'(MIN_GAIN_MDB)) g = longint'(MIN_GAIN_MDB);
                if (g > longint'(MAX_GAIN_MDB)) g = longint'(MAX_GAIN_MDB);
                if (32'(g) != rx_gain[ag_ch]) begin
                    rx_gain[ag_ch] <= 32'(g);
                    c_agc   <= c_agc + 32'd1;
                    gn_pend <= 1'b1;
                    gn_msg  <= mk_gain({6'd0, ag_ch}, 32'(g), ag_at, 1'b0);
                end
                st_q <= ret_ag;
            end

            // publish: one state event per channel whose state changed, then the state properties
            S_PB0: begin
                pb_i <= '0;
                st_q <= S_PB1;
            end
            S_PB1: begin
                if (pb_i == 4'd8) begin
                    logic [31:0] packed_st;
                    logic [7:0]  g [2];
                    packed_st = '0;
                    for (int d = 0; d < 2; d++) begin
                        g[d] = STATE_IDLE;
                        for (int c = 0; c < NC; c++) begin
                            if (c < (d == 0 ? int'(tx_n) : int'(rx_n))) begin
                                logic [7:0] s;
                                s = state_of(d[0], 2'(c), now_q);
                                packed_st[16*d + 4*c +: 4] = s[3:0];
                                if (s == STATE_RESETTING || (s == STATE_PROCESSING && g[d] != STATE_RESETTING) ||
                                    (s == STATE_TUNING && g[d] == STATE_IDLE)) g[d] = s;
                            end
                        end
                    end
                    chan_states_q <= packed_st;
                    tx_state_q    <= g[0];
                    rx_state_q    <= g[1];
                    busy_cmd      <= 1'b0;
                    st_q          <= ret_pb;
                end else begin
                    logic       d;
                    logic [1:0] c;
                    logic [7:0] s;
                    d = pb_i[2];
                    c = pb_i[1:0];
                    s = state_of(d, c, now_q);
                    if ({1'b0, c} >= (d ? rx_n : tx_n) || s == last_state[d][c]) begin
                        pb_i <= pb_i + 4'd1;
                    end else if (!ev_pend) begin
                        last_state[d][c] <= s;
                        ev_pend <= 1'b1;
                        ev_msg  <= mk_event(EV_STATE, 8'(1 << c), 32'd0, now_q, {7'd0, d}, s);
                        pb_i    <= pb_i + 4'd1;
                    end
                end
            end

            default: st_q <= S_IDLE;
            endcase
        end
    end

    // ------------------------------------------------------------------ outputs
    assign prop_full_duplex        = FULL_DUPLEX;
    assign prop_min_carrier_hz     = MIN_CARRIER_HZ;
    assign prop_max_carrier_hz     = MAX_CARRIER_HZ;
    assign prop_max_sample_rate_hz = MAX_RATE_HZ;
    assign prop_min_gain_mdb       = 32'(MIN_GAIN_MDB);
    assign prop_max_gain_mdb       = 32'(MAX_GAIN_MDB);
    assign prop_tuning_duration_ns = TUNING_NS;
    assign prop_time_coupling      = TIME_COUPLING;
    assign prop_time_uncertainty_ns = TIME_UNC_NS;
    assign prop_tx_state           = tx_state_q;
    assign prop_rx_state           = rx_state_q;
    assign prop_channel_states     = chan_states_q;
    assign prop_bursts_started     = c_started;
    assign prop_bursts_done        = c_done;
    assign prop_late_requests      = c_late;
    assign prop_tx_blocks          = c_txb;
    assign prop_rx_blocks          = c_rxb;
    assign prop_tx_underflows      = c_under;
    assign prop_rx_overflows       = c_over;
    assign prop_tx_discarded       = c_disc;
    assign prop_strobes            = c_strobes;
    assign prop_strobe_timeouts    = c_stimeouts;
    assign prop_policy_actions     = c_policy;
    assign prop_agc_changes        = c_agc;
    assign prop_rx_packet_length   = {23'd0, pkt_len_q};

    // status: engine busy, block waiting, rx0 sending, silenced, unknown or malformed commands
    assign status = {c_badcmd[15:0], 8'd0, 3'd0, silenced_q, eg_busy, in_st == IN_WAIT, busy_cmd, st_q != S_IDLE};

    logic unused_ok;
    assign unused_ok = &{1'b0, s_tx0_tkeep, hd_time, cur_carrier, cur_bw, cur_gain, args_q[287:232], dv_r, dv_zero,
                         dv_busy, ev_level, er_level, gn_level, tx_slot_ok, ed_r, ed_zero, ed_busy, eg_raddr[8],
                         ag_m[63:62]};

endmodule

`default_nettype wire
