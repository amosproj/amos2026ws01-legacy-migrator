/**
 * `POST /api/comparison` bodies shaped like the real step-05 → step-06 response
 * (trimmed to one component, with the extra fields the frontend ignores).
 */

const zero = { added: 0, removed: 0, modified: 0, moved: 0, movedModified: 0, unchanged: 0 };

export const MONOLITH_EARLIER_SHA = 'fc150cc6abc1b080dfbc557514cd04299b9d031f';
export const MONOLITH_LATER_SHA = '73ab85cde6ed245fb199373fe4c3d726f3e1eb4b';

export function readyComparisonPayload() {
  return {
    state: 'ready',
    earlier: {
      stage: 'step-05',
      snapshotId: '9bb94aae47580d0b594e9ce76f92a3243a574159f98f0481670aba3ffa0d3c0e',
    },
    later: {
      stage: 'step-06',
      snapshotId: '13ecec1f35c7da91a6801b1be81d691207b30d172b629073e038fab09defe899',
    },
    problems: [],
    components: [
      {
        repoId: 'legacy-example-monolith',
        status: 'modified',
        earlierCommitSha: MONOLITH_EARLIER_SHA,
        laterCommitSha: MONOLITH_LATER_SHA,
        files: { ...zero, removed: 1, moved: 20, movedModified: 9 },
        symbols: { ...zero, added: 3, moved: 158 },
        relationships: { ...zero, added: 1, unchanged: 40 },
        changedFilesByCategory: {
          code: { ...zero, moved: 20 },
          db_access: { ...zero, removed: 1, movedModified: 9 },
          deployment: { ...zero, unchanged: 2 },
        },
      },
    ],
    unattributedSymbols: { ...zero, added: 1, unchanged: 65 },
    unattributedRelationships: zero,
    files: [
      {
        repoId: 'legacy-example-monolith',
        path: 'src/main/java/org/pwte/example/domain/AbstractCustomer.java',
        previousPath: 'CustomerOrderServices/ejbModule/org/pwte/example/domain/AbstractCustomer.java',
        status: 'moved',
        category: 'code',
        earlierContentSha256: 'e140',
        laterContentSha256: 'e140',
        earlierEvidence: `git:legacy-example-monolith@${MONOLITH_EARLIER_SHA}:CustomerOrderServices/ejbModule/org/pwte/example/domain/AbstractCustomer.java`,
        laterEvidence: `git:legacy-example-monolith@${MONOLITH_LATER_SHA}:src/main/java/org/pwte/example/domain/AbstractCustomer.java`,
      },
      {
        repoId: 'legacy-example-monolith',
        path: 'Database/createOrderDB.sql',
        previousPath: null,
        status: 'removed',
        category: 'db_access',
        earlierContentSha256: 'abcd',
        laterContentSha256: null,
        earlierEvidence: `git:legacy-example-monolith@${MONOLITH_EARLIER_SHA}:Database/createOrderDB.sql`,
        laterEvidence: null,
      },
    ],
    symbols: [
      {
        repoId: 'legacy-example-monolith',
        qualifiedName: 'src/main/java/org/pwte/example/client/CatalogClient.java::CatalogClient',
        previousQualifiedName: null,
        recordType: 'SymbolObservation',
        kind: 'symbol',
        path: 'src/main/java/org/pwte/example/client/CatalogClient.java',
        previousPath: null,
        status: 'added',
        earlierObservationIds: [],
        laterObservationIds: ['53fd'],
        earlierEvidence: [],
        laterEvidence: [
          `git:legacy-example-monolith@${MONOLITH_LATER_SHA}:src/main/java/org/pwte/example/client/CatalogClient.java#L5-L40`,
        ],
      },
      {
        repoId: null,
        qualifiedName: 'configproperty',
        previousQualifiedName: null,
        recordType: 'ExternalSymbolObservation',
        kind: 'external',
        path: null,
        previousPath: null,
        status: 'added',
        earlierObservationIds: [],
        laterObservationIds: ['abcd'],
        earlierEvidence: [],
        laterEvidence: [],
      },
    ],
    relationships: [
      {
        relationshipType: 'CALLS',
        source: {
          repoId: 'legacy-example-monolith',
          qualifiedName: 'CategoryResource.java::.list()',
        },
        target: {
          repoId: 'legacy-example-monolith',
          qualifiedName: 'CatalogClient.java::.fetchCategories()',
        },
        status: 'added',
        earlierCount: 0,
        laterCount: 1,
        earlierEvidence: [],
        laterEvidence: [
          `git:legacy-example-monolith@${MONOLITH_LATER_SHA}:src/main/java/org/pwte/example/resources/CategoryResource.java#L67-L67`,
        ],
      },
    ],
    earlierUnmappedRelationships: 0,
    laterUnmappedRelationships: 2,
  };
}

export function insufficientComparisonPayload() {
  return {
    state: 'insufficient_data',
    earlier: { stage: 'step-05', snapshotId: null },
    later: { stage: 'step-06', snapshotId: null },
    problems: ['step-06: no analyzed run for this stage'],
    components: [],
    unattributedSymbols: zero,
    unattributedRelationships: zero,
    files: [],
    symbols: [],
    relationships: [],
    earlierUnmappedRelationships: 0,
    laterUnmappedRelationships: 0,
  };
}

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status });
}
