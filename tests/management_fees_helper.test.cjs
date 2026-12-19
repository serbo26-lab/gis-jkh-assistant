const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const source = fs.readFileSync(path.join(__dirname, "../browser-extension/background.js"), "utf8");
const base = "/agreements/api/rest/services/agreements/management/payment";
const org = {ogrn: "1022600000540", organizationRootGuid: "org-root"};
const contract = {guid: "contract-root", versionGuid: "contract-version", objectRootGuid: "object-root",
  fiasHouseGuid: "fias-house", number: "TEST", date: "2020-01-01", from: "2020-01-01", to: "2030-12-31"};
const protocol = {votingGuid: "protocol-root-old", votingVersionGuid: "protocol-version-old",
  protocolCode: "1", protocolDate: "2020-01-01", meetingType: "OWNERS", eligible: true, cancelled: false,
  fiasHouseCodes: ["fias-house"]};
const document = {contract, amount: "15.12", start: "2026-01-01", end: "2026-12-31", protocol};

const agendaIds = {votingGuid: "00000000-0000-4000-8000-000000000001",
  votingVersionGuid: "00000000-0000-4000-8000-000000000002"};

function fixture(options = {}) {
  const calls = [];
  const object = {rootEntityGuid: "object-root", fiasHouseAddress: {houseRef: {code: "fias-house"}},
    managedDateStart: "01.01.2020", managedDateEnd: "31.12.2030"};
  const contractDto = {guid: "contract-root", versionInfoDTO: {guid: "contract-version", versionNumber: 1},
    agreementType: "MANAGEMENT", published: true, managementOrgRootGuid: "org-root",
    managementOrg: {ogrn: org.ogrn}, effectiveDate: "01.01.2020", endDate: "31.12.2030",
    number: "TEST", signDate: "01.01.2020", managedObjectList: [object], ...options.contract};
  const state = {records: options.records || [], protocols: options.protocols || [protocol,
    {...protocol, votingGuid: "protocol-root-new", votingVersionGuid: "protocol-version-new", protocolDate: "2025-01-01"}]};
  const http = async config => {
    calls.push(JSON.parse(JSON.stringify(config)));
    const {url, method} = config;
    if (url === "/ppa/api/rest/services/ppa/organizations/details") return {data: {
      guid: "org-version", registryOrganizationRootEntityGuid: "org-root", ogrn: org.ogrn, shortName: "TEST UO"}};
    const contracts = options.contracts || [contractDto];
    if (url.endsWith("/documents/search")) return {data: contracts.map(c => ({...c, managementOrgOgrn: org.ogrn, totalCount: contracts.length}))};
    if (url.includes("/managements/versions/")) return {data: contracts.find(c => url.endsWith(c.versionInfoDTO.guid))};
    if (method === "GET" && url === "/voting/api/rest/services/protocol/" + agendaIds.votingGuid) {
      return {data: options.agenda};
    }
    const protocolSearch = url.match(/^\/voting\/api\/rest\/services\/protocol\/search-lite\?page=(\d+)&itemsPerPage=10$/);
    if (protocolSearch && method === "POST") {
      if (options.protocolError) throw {config, ...options.protocolError};
      const offset = (Number(protocolSearch[1]) - 1) * 10;
      return {data: options.protocolPage || {items: state.protocols.slice(offset, offset + 10), total: state.protocols.length}};
    }
    if (url.startsWith(base + "/search;")) {
      if (options.feeLists?.[config.data.agreementRootGuid]) return {data: options.feeLists[config.data.agreementRootGuid]};
      const records = state.records.filter(r => r.agreementRootGuid === config.data.agreementRootGuid);
      return {data: {items: records, totalCount: records.length}};
    }
    if (url === base + "/" && ["POST", "PUT"].includes(method) && options.periodValidationError) {
      const data = {title: "LogicValidationException", details: {
        logicExceptionType: "MP_NOT_CORRESPOND_MANAGEMENT_AGR_PERIOD", type: "MP_NOT_CORRESPOND_MANAGEMENT_AGR_PERIOD"}};
      throw {status: 400, data: options.rawValidationError ? JSON.stringify(data) : data};
    }
    if (url === base + "/" && method === "POST") {
      assert.equal(config.transformResponse[0]("fee-root"), "fee-root",
        "a bare UUID advertised as JSON must bypass Angular's default JSON parser");
      if (options.createError) throw new Error("TEST uncertain connection");
      state.records.push(remote({...config.data}));
      return {data: "fee-root"}; // The recorded server returns a bare UUID, not an object.
    }
    if (url === base + "/" && method === "PUT") {
      if (options.updateError) throw new Error("TEST update rejected");
      const wasPublished = state.records[0].status === "APPROVED";
      state.records[0] = remote({...config.data, status: "DRAFT", lastUpdate: "updated",
        versionInfo: wasPublished ? {guid: "fee-version-2", versionNumber: 2} : config.data.versionInfo});
      return {data: ""};
    }
    if (url === base + "/approval") {
      if (options.approvalError) throw new Error("TEST approval rejected");
      if (!options.unconfirmed) state.records[0].status = "APPROVED";
      return {data: ""};
    }
    if (url === base + "/termination") {
      state.records[0].status = "TERMINATED";
      state.records[0].versionInfo = {guid: "fee-version-2", versionNumber: 2};
      return {data: ""};
    }
    if (url === base + "/fee-root") return {data: state.records[0]};
    throw new Error("Unexpected mock request: " + method + " " + url);
  };
  const context = vm.createContext({chrome: {tabs: {query: async () => []},
    alarms: {create() {}, onAlarm: {addListener() {}}}},
    fetch: () => new Promise(() => {}), setTimeout() {}, clearTimeout() {}, setInterval() {}, clearInterval() {}});
  vm.runInContext(source, context);
  const element = {};
  context.document = {body: element, documentElement: element, querySelector: () => element};
  context.window = {angular: {element: () => ({injector: () => ({get: () => http})})}};
  async function run(type, payload = {}) {
    context.command = {type, payload: JSON.parse(JSON.stringify({organizationContext: org,
      fiasHouseGuid: "fias-house", contract, document, ...payload}))};
    return JSON.parse(JSON.stringify(await vm.runInContext("runGisCommand(command)", context)));
  }
  return {calls, state, run};
}
function remote(updates = {}) {
  return {guid: "fee-root", lastUpdate: "revision-1", agreementRootGuid: "contract-root",
    managedObjectRootGuid: "object-root", agreementType: "MANAGEMENT", status: "DRAFT", type: "BY_PROTOCOL",
    protocolFromVoting: true, ownerVotingGuidList: [protocol.votingGuid],
    ownerVotingList: [{votingGuid: protocol.votingGuid, votingVersionGuid: protocol.votingVersionGuid,
      number: "1", date: "01.01.2020"}], managementPayment: "15.12",
    period: {from: "01.01.2026", to: "31.12.2026"}, versionInfo: {guid: "fee-version-1", versionNumber: 1}, ...updates};
}
function writes(calls) { return calls.filter(c => c.url.startsWith(base) && !c.url.includes("/search;") && c.method !== "GET"); }

function agreement(guid, version, status) {
  return {guid, versionInfoDTO: {guid: version}, agreementStatus: status,
    agreementType: "MANAGEMENT", published: true, managementOrgRootGuid: "org-root",
    managementOrg: {ogrn: org.ogrn}, number: guid, effectiveDate: "01.01.2020", endDate: "31.12.2030",
    managedObjectList: [{rootEntityGuid: guid === "contract-root" ? "object-root" : "old-object",
      fiasHouseAddress: {houseRef: {code: "fias-house"}}, managedDateStart: "01.01.2020", managedDateEnd: "31.12.2030"}]};
}

for (const oldResponse of [{items: null, totalCount: 0}, {totalCount: "0"}, {unknown: true}]) {
  test(`old agreement does not hide the running agreement: ${JSON.stringify(oldResponse)}`, async () => {
    const f = fixture({contracts: [agreement("old-root", "old-version", "TERMINATED"),
      agreement("contract-root", "contract-version", "RUNNING")],
      feeLists: {"old-root": oldResponse}, records: [remote({status: "APPROVED"})]});
    const reply = await f.run("load_management_fees");
    assert.equal(reply.ok, true, reply.error);
    assert.equal(reply.result.contracts.length, 2);
    assert.equal(reply.result.records.length, 1);
    assert.equal(reply.result.records[0].record.guid, "fee-root");
    assert.equal(reply.result.contractErrors.length, oldResponse.unknown ? 1 : 0);
    assert.equal(writes(f.calls).length, 0);
    const protocolsCall = f.calls.find(c => c.url.includes("/protocol/search-lite"));
    assert.match(protocolsCall.headers["State-GUID"], /contract-version/);
  });
}

test("protocol search uses the GIS query string and filters on every page", async () => {
  const protocols = Array.from({length: 11}, (_, i) => ({
    ...protocol, votingGuid: `root-${i}`, votingVersionGuid: `version-${i}`,
  }));
  const f = fixture({protocols});
  const reply = await f.run("load_management_fees");
  assert.equal(reply.ok, true, reply.error);
  assert.deepEqual(reply.result.protocols.map(p => p.votingGuid), protocols.map(p => p.votingGuid));
  const queries = f.calls.filter(c => c.url.includes("/protocol/search-lite"));
  assert.deepEqual(queries.map(c => c.url), [
    "/voting/api/rest/services/protocol/search-lite?page=1&itemsPerPage=10",
    "/voting/api/rest/services/protocol/search-lite?page=2&itemsPerPage=10",
  ]);
  for (const query of queries) {
    assert.deepEqual(query.data, {fiasHouseCodes: ["fias-house"], eligible: true,
      meetingTypes: ["OWNERS"], questionTypeCodes: ["12.1", "15.1"], decisionIsMade: true});
  }
  assert.equal(writes(f.calls).length, 0);
});

test("voting service failure preserves fees and their basis but never authorizes a write", async () => {
  const data = {title: "VtRuntimeException", exception: {stackTrace: ["internal"]}};
  for (const protocolError of [{status: 400, data}, {status: 500, data: JSON.stringify(data)}, {status: 503}]) {
    const f = fixture({protocolError, records: [remote({status: "APPROVED"})]});
    const reply = await f.run("load_management_fees");
    assert.equal(reply.ok, true, reply.error);
    assert.equal(reply.result.protocolsUnavailable, true);
    assert.deepEqual(reply.result.protocols, []);
    assert.equal(reply.result.records[0].record.ownerVotingList[0].votingGuid, protocol.votingGuid);
    for (const type of ["load_fee_protocols", "save_management_fee_project", "save_and_approve_management_fee"]) {
      const failed = await f.run(type);
      assert.equal(failed.ok, false);
      assert.match(failed.error, /список протоколов/);
      assert.doesNotMatch(failed.error, /stackTrace|VtRuntimeException/);
    }
    assert.equal(writes(f.calls).length, 0);
  }
});

test("a rejected session during protocol lookup still fails the import", async () => {
  for (const status of [401, 403]) {
    const f = fixture({protocolError: {status, data: "Access denied"}});
    assert.equal((await f.run("load_management_fees")).ok, false);
  }
});

test("absent fee list with absent count is not reported as an empty successful import", async () => {
  const f = fixture({feeLists: {"contract-root": {items: null}}});
  const reply = await f.run("load_management_fees");
  assert.equal(reply.ok, false);
  assert.match(reply.error, /Не удалось прочитать/);
  assert.equal(writes(f.calls).length, 0);
});

test("positive count without returned rows is not a successful empty import", async () => {
  const f = fixture({feeLists: {"contract-root": {items: [], totalCount: 1}}});
  const reply = await f.run("load_management_fees");
  assert.equal(reply.ok, false);
  assert.equal(writes(f.calls).length, 0);
});

test("a house without registry protocols still imports its existing fee and scanned basis", async () => {
  const f = fixture({protocolPage: {items: null, total: 0}, records: [remote({status: "APPROVED",
    protocolFromVoting: false, ownerVotingList: [], ownerVotingGuidList: [], managementProtocols: [{guid: "scan"}]})]});
  const reply = await f.run("load_management_fees");
  assert.equal(reply.ok, true, reply.error);
  assert.equal(reply.result.records.length, 1);
  assert.deepEqual(reply.result.protocols, []);
  assert.equal(reply.result.records[0].record.hasScanBasis, true);
  assert.equal(reply.result.records[0].record.hasOtherDetails, false);
});

test("read accepts a published period outside the agreement without changing its dates", async () => {
  const f = fixture({records: [remote({status: "APPROVED", period: {from: "01.06.2019", to: "31.05.2024"}})]});
  const reply = await f.run("load_management_fees");
  assert.equal(reply.ok, true, reply.error);
  assert.equal(reply.result.records[0].record.period.from, "2019-06-01");
  assert.equal(writes(f.calls).length, 0);
});

test("can replace a scanned basis with the selected registry protocol on an existing published record", async () => {
  const f = fixture({records: [remote({status: "APPROVED", protocolFromVoting: false,
    ownerVotingGuidList: [], ownerVotingList: null, managementProtocols: [{guid: "old-scan"}], managementPayment: "14.00"})]});
  const reply = await f.run("save_management_fee_project", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
  assert.equal(reply.ok, true, reply.error);
  const sent = writes(f.calls);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].method, "PUT");
  assert.deepEqual(sent[0].data.managementProtocols, []);
  assert.deepEqual(sent[0].data.ownerVotingGuidList, [protocol.votingGuid]);
  assert.equal(reply.result.record.guid, "fee-root");
});

test("annuls an out-of-management fee with a scanned basis without validating a new protocol", async () => {
  const f = fixture({records: [remote({status: "APPROVED", protocolFromVoting: false,
    ownerVotingGuidList: [], ownerVotingList: null, managementProtocols: [{guid: "old-scan"}],
    period: {from: "01.06.2019", to: "31.05.2024"}})]});
  const reply = await f.run("annul_management_fee", {remoteGuid: "fee-root", lastUpdate: "revision-1",
    document: null, reason: "Вымышленное исправление"});
  assert.equal(reply.ok, true, reply.error);
  assert.equal(writes(f.calls).length, 1);
  assert.equal(writes(f.calls)[0].url, base + "/termination");
});

test("loads the recorded agreement shape and keeps equal protocol numbers distinguishable by date and ID", async () => {
  const f = fixture({records: [remote(), remote({guid: "other-house", managedObjectRootGuid: "other-object"})]});
  const reply = await f.run("load_management_fees");
  assert.equal(reply.ok, true, reply.error);
  assert.equal(reply.result.contracts[0].objectRootGuid, "object-root");
  assert.equal(reply.result.records.length, 1);
  assert.deepEqual(reply.result.protocols.map(p => p.protocolDate), ["2020-01-01", "2025-01-01"]);
  assert.equal(writes(f.calls).length, 0);
});

test("creates only a draft using the explicitly selected older protocol, then reads the saved state", async () => {
  const f = fixture();
  const reply = await f.run("save_management_fee_project");
  assert.equal(reply.ok, true, reply.error);
  const sent = writes(f.calls);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].method, "POST");
  assert.deepEqual(sent[0].data.ownerVotingGuidList, ["protocol-root-old"]);
  assert.equal(sent[0].data.status, "DRAFT");
  assert.equal(sent[0].data.period.from, "01.01.2026");
  assert.match(sent[0].headers["State-GUID"], /BY_PROTOCOL\/kirp\/payment\/add$/);
  assert.equal(reply.result.record.status, "DRAFT");
});

for (const [name, options, payload, error] of [
  ["missing basis", {protocols: []}, {}, /протокол/],
  ["protocol from another house", {protocols: [{...protocol, fiasHouseCodes: ["other-house"]}]}, {}, /протокол/],
  ["wrong agreement organization", {contract: {managementOrg: {ogrn: "0000000000000"}}}, {}, /не соответствует/],
  ["wrong managed object", {contract: {managedObjectList: []}}, {}, /не соответствует/],
  ["no selected organization", {}, {organizationContext: null}, /Выберите УО/],
  ["out of contract dates", {}, {document: {...document, start: "2019-01-01"}}, /Период/],
  ["nonexistent date", {}, {document: {...document, end: "2026-02-30"}}, /дат/],
]) {
  test(`rejects ${name} before any fee write`, async () => {
    const f = fixture(options), reply = await f.run("save_management_fee_project", payload);
    assert.equal(reply.ok, false);
    assert.match(reply.error, error);
    assert.equal(writes(f.calls).length, 0);
  });
}

test("does not create a duplicate after a lost create response", async () => {
  const f = fixture({records: [remote()]});
  const reply = await f.run("save_management_fee_project");
  assert.equal(reply.ok, true, reply.error);
  assert.equal(reply.result.record.guid, "fee-root");
  assert.equal(writes(f.calls).length, 0);
});

test("blocks changed projects using lastUpdate without overwriting them", async () => {
  const f = fixture({records: [remote({managementPayment: "16.00", lastUpdate: "changed-elsewhere"})]});
  const reply = await f.run("save_management_fee_project", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
  assert.equal(reply.ok, false);
  assert.equal(writes(f.calls).length, 0);
});

test("updates a draft through the recorded resource service's PUT endpoint", async () => {
  const f = fixture({records: [remote({managementPayment: "16.00"})]});
  const reply = await f.run("save_management_fee_project", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
  assert.equal(reply.ok, true, reply.error);
  assert.equal(writes(f.calls)[0].method, "PUT");
  assert.equal(reply.result.record.managementPayment, "15.12");
});

test("approval is separate and requires a readback of APPROVED", async () => {
  for (const unconfirmed of [false, true]) {
    const f = fixture({records: [remote()], unconfirmed});
    const reply = await f.run("approve_management_fee", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
    assert.equal(reply.ok, !unconfirmed, reply.error);
    assert.equal(writes(f.calls)[0].url, base + "/approval");
    assert.deepEqual(writes(f.calls)[0].data, {entityGuid: "fee-root", lastUpdate: "revision-1"});
  }
});

test("annuls fee information, preserves its identity and reads TERMINATED; never terminates a contract", async () => {
  const f = fixture({records: [remote({status: "APPROVED"})]});
  const reply = await f.run("annul_management_fee", {remoteGuid: "fee-root", lastUpdate: "revision-1", reason: "TEST reason"});
  assert.equal(reply.ok, true, reply.error);
  assert.equal(reply.result.record.status, "TERMINATED");
  assert.equal(reply.result.record.guid, "fee-root");
  assert.equal(writes(f.calls)[0].url, base + "/termination");
});

test("rejects approval after the selected protocol was revised", async () => {
  const f = fixture({records: [remote()], protocols: [{...protocol, votingVersionGuid: "revised-version"}]});
  const reply = await f.run("approve_management_fee", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
  assert.equal(reply.ok, false);
  assert.equal(writes(f.calls).length, 0);
});

test("does not erase detailed fee breakdowns while updating a simplified project", async () => {
  const f = fixture({records: [remote({managementPayment: "16.00", managementWorkPaymentInfo: [{test: "keep"}]})]});
  const reply = await f.run("save_management_fee_project", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
  assert.equal(reply.ok, false);
  assert.equal(writes(f.calls).length, 0);
  assert.equal(f.state.records[0].managementWorkPaymentInfo[0].test, "keep");
});

test("published amendment uses PUT with the published snapshot, keeps the basis, and reads back a new DRAFT version", async () => {
  const f = fixture({records: [remote({status: "APPROVED", managementPayment: "14.00"})]});
  const reply = await f.run("save_management_fee_project", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
  assert.equal(reply.ok, true, reply.error);
  const sent = writes(f.calls);
  assert.equal(sent.length, 1);
  assert.equal(sent[0].method, "PUT");
  assert.equal(sent[0].data.status, "APPROVED");
  assert.equal(sent[0].data.guid, "fee-root");
  assert.deepEqual(sent[0].data.ownerVotingGuidList, [protocol.votingGuid]);
  assert.equal(reply.result.record.status, "DRAFT");
  assert.equal(reply.result.record.guid, "fee-root");
  assert.equal(reply.result.record.versionInfo.guid, "fee-version-2");
});

test("save-and-place executes update, reads its new lastUpdate, then approval; retains day dates and protocol", async () => {
  const f = fixture({records: [remote({status: "APPROVED", managementPayment: "14.00"})]});
  const edited = {...document, start: "2021-07-01", end: "2022-06-30"};
  const reply = await f.run("save_and_approve_management_fee", {remoteGuid: "fee-root", lastUpdate: "revision-1", document: edited});
  assert.equal(reply.ok, true, reply.error);
  const sent = writes(f.calls);
  assert.equal(sent.length, 2);
  assert.equal(sent[0].url, base + "/");
  assert.equal(sent[1].url, base + "/approval");
  assert.deepEqual(sent[0].data.period, {from: "01.07.2021", to: "30.06.2022"});
  assert.deepEqual(sent[1].data, {entityGuid: "fee-root", lastUpdate: "updated"});
  assert.equal(reply.result.record.status, "APPROVED");
  assert.equal(reply.result.record.versionInfo.versionNumber, 2);
  assert.equal(reply.result.record.ownerVotingList[0].votingGuid, protocol.votingGuid);
  assert.equal(reply.result.record.ownerVotingList[0].votingVersionGuid, protocol.votingVersionGuid);
});

test("direct placement of a new project performs create and approval without a second create", async () => {
  const f = fixture();
  const reply = await f.run("save_and_approve_management_fee");
  assert.equal(reply.ok, true, reply.error);
  assert.deepEqual(writes(f.calls).map(call => call.url), [base + "/", base + "/approval"]);
  assert.equal(reply.result.record.status, "APPROVED");
});

test("direct placement reports the saved draft when approval fails", async () => {
  const f = fixture({records: [remote({status: "APPROVED", managementPayment: "14.00"})], approvalError: true});
  const reply = await f.run("save_and_approve_management_fee", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
  assert.equal(reply.ok, false);
  assert.match(reply.error, /Проект сохранён в ГИС\. Размещение не подтверждено/);
  assert.equal(f.state.records[0].status, "DRAFT");
  assert.equal(f.state.records[0].managementPayment, "15.12");
});

test("failed update does not proceed to approval", async () => {
  const f = fixture({records: [remote({status: "APPROVED", managementPayment: "14.00"})], updateError: true});
  const reply = await f.run("save_and_approve_management_fee", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
  assert.equal(reply.ok, false);
  assert.equal(writes(f.calls).length, 1);
  assert.equal(f.state.records[0].status, "APPROVED");
  assert.equal(f.state.records[0].managementPayment, "14.00");
});

for (const type of ["save_management_fee_project", "approve_management_fee", "save_and_approve_management_fee"]) {
  test(`annulled records cannot be changed or restored by ${type}`, async () => {
    const f = fixture({records: [remote({status: "TERMINATED"})]});
    const before = JSON.stringify(f.state.records);
    const reply = await f.run(type, {remoteGuid: "fee-root", lastUpdate: "revision-1"});
    assert.equal(reply.ok, false);
    assert.equal(writes(f.calls).length, 0);
    assert.equal(JSON.stringify(f.state.records), before);
  });
}

test("approval cannot report unsaved changes as placed merely because an older version is APPROVED", async () => {
  const f = fixture({records: [remote({status: "APPROVED", managementPayment: "14.00"})]});
  const reply = await f.run("approve_management_fee", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
  assert.equal(reply.ok, false);
  assert.equal(writes(f.calls).length, 0);
});

test("dates keep explicit days rather than being rounded to month boundaries", async () => {
  const f = fixture();
  const reply = await f.run("save_management_fee_project", {document: {...document, start: "2024-07-12", end: "2025-06-18"}});
  assert.equal(reply.ok, true, reply.error);
  assert.deepEqual(writes(f.calls)[0].data.period, {from: "12.07.2024", to: "18.06.2025"});
});

test("an unchanged already-published amendment does not create a redundant draft or call approval", async () => {
  const f = fixture({records: [remote({status: "APPROVED"})]});
  const reply = await f.run("save_and_approve_management_fee", {remoteGuid: "fee-root", lastUpdate: "revision-1"});
  assert.equal(reply.ok, true, reply.error);
  assert.equal(reply.result.record.status, "APPROVED");
  assert.equal(writes(f.calls).length, 0);
  assert.equal(f.calls.filter(call => call.url === base + "/fee-root").length, 1);
});

for (const editing of [false, true]) {
  test(`rejects a ${editing ? "published amendment" : "new tariff"} before management starts, as recorded in the boundary HAR`, async () => {
    // Cached contract says January; fresh GIS metadata says July. The helper
    // must enforce the fresh boundary without sending a fee POST/PUT.
    const f = fixture({contract: {effectiveDate: "01.07.2020"},
      records: editing ? [remote({status: "APPROVED"})] : []});
    const before = JSON.stringify(f.state.records);
    const reply = await f.run("save_management_fee_project", {
      document: {...document, start: editing ? "2020-06-01" : "2020-01-01",
        end: editing ? "2021-06-30" : "2020-02-01"},
      ...(editing ? {remoteGuid: "fee-root", lastUpdate: "revision-1"} : {})});
    assert.equal(reply.ok, false);
    assert.match(reply.error, /срок управления/);
    assert.match(reply.error, /01\.07\.2020/);
    assert.equal(writes(f.calls).length, 0);
    assert.equal(JSON.stringify(f.state.records), before);
  });
}

test("accepts the exact first day of management without shifting the tariff's day precision", async () => {
  const f = fixture({contract: {effectiveDate: "01.07.2020"}});
  const reply = await f.run("save_management_fee_project", {document: {...document, start: "2020-07-01", end: "2021-06-30"}});
  assert.equal(reply.ok, true, reply.error);
  assert.deepEqual(writes(f.calls)[0].data.period, {from: "01.07.2020", to: "30.06.2021"});
});

for (const editing of [false, true]) {
  for (const raw of [false, true]) {
    test(`explains the recorded HTTP400 period rejection for ${editing ? "PUT" : "POST"} with ${raw ? "raw" : "parsed"} JSON`, async () => {
      const f = fixture({periodValidationError: true, rawValidationError: raw,
        records: editing ? [remote({status: "APPROVED", managementPayment: "14.00"})] : []});
      const before = JSON.stringify(f.state.records);
      const reply = await f.run("save_management_fee_project", editing ? {remoteGuid: "fee-root", lastUpdate: "revision-1"} : {});
      assert.equal(reply.ok, false);
      assert.match(reply.error, /ГИС отклонила период платы/);
      assert.match(reply.error, /Обновите сведения о договоре/);
      assert.doesNotMatch(reply.error, /MP_NOT_CORRESPOND|LogicValidationException/);
      assert.equal(writes(f.calls).length, 1);
      assert.equal(JSON.stringify(f.state.records), before);
    });
  }
}

test("agenda requests only the selected meeting and returns original text, votes and no personal data", async () => {
  const name = "  Вопрос № 8: <текст> & условия договора  ";
  const f = fixture({agenda: {...agendaIds, voteInitiators: ["private"], hasQuestionsWithDecision: false,
    madeDecisionList: [{question: {questionNumber: 8, questionName: name, hasDecision: false},
      votingResume: "DECISION_IS_MADE", votingResultTrue: "246.8", votingResultFalse: 0,
      votingResultAbstent: "0", participants: ["private"]},
      {question: {questionName: "Ещё один вопрос"}}]}});
  const reply = await f.run("load_fee_protocol_agenda", agendaIds);
  assert.equal(reply.ok, true, reply.error);
  assert.deepEqual(reply.result, {...agendaIds, questions: [
    {number: "8", text: name, result: "DECISION_IS_MADE", yes: "246.8", no: "0", abstained: "0"},
    {number: "", text: "Ещё один вопрос", result: "", yes: "", no: "", abstained: ""}]});
  assert.ok(f.calls.every(c => c.method === "GET"));
  assert.equal(f.calls.filter(c => c.url.includes("/voting/")).length, 1);
});

test("missing agenda is distinct from malformed or mismatched data", async () => {
  for (const madeDecisionList of [undefined, null, []]) {
    const f = fixture({agenda: {...agendaIds, madeDecisionList}});
    const reply = await f.run("load_fee_protocol_agenda", agendaIds);
    assert.deepEqual(reply.result, {...agendaIds, questions: []});
  }
  for (const invalid of [{votingVersionGuid: "other"}, {votingGuid: "other"}, {cancelled: true},
    {fiasHouseCodes: ["other"]}, {madeDecisionList: {}}, {madeDecisionList: [{question: {}}]}]) {
    const f = fixture({agenda: {...agendaIds, ...invalid}});
    assert.equal((await f.run("load_fee_protocol_agenda", agendaIds)).ok, false);
  }
  const f = fixture();
  assert.equal((await f.run("load_fee_protocol_agenda", {...agendaIds, votingGuid: "../other"})).ok, false);
  assert.ok(!f.calls.some(c => c.url.includes("/voting/")));
});

test("the protocol list includes voting form without prefetching meeting cards", async () => {
  const f = fixture({protocols: [{...protocol, votingForm: "Очное голосование"}]});
  const reply = await f.run("load_fee_protocols");
  assert.equal(reply.result.protocols[0].votingForm, "Очное голосование");
  assert.equal(f.calls.filter(c => c.url.includes("/voting/")).length, 1);
});
