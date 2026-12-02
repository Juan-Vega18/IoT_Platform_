import { useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import { api } from '../../api/endpoints'
import { ReceptionsTable } from '../../components/Evidence'
import { Empty, ErrorState, SkeletonRows } from '../../components/States'
import { ReceptionFilters, usePager } from '../EvidencePage'
import { classificationLabel, known } from '../../lib/labels'

export function ReceptionsTab({ nodeId }: { nodeId: string }) {
  const [sp] = useSearchParams()
  const status = sp.get('estado') ?? ''
  const cls = sp.get('clase') ?? ''
  const pager = usePager()
  const q = useQuery({
    queryKey: ['raw', nodeId, status, cls, pager.cursor],
    queryFn: () => api.rawMessages({ node_id: nodeId, validation_status: status === 'ACCEPTED' || status === 'REJECTED' ? status : undefined, classification: known(classificationLabel, cls) ? cls : undefined, limit: 50, cursor: pager.cursor }),
    placeholderData: (prev) => prev,
  })
  return (
    <div className="stack">
      <ReceptionFilters />
      {q.isLoading ? (
        <SkeletonRows rows={8} cols={7} />
      ) : q.isError ? (
        <ErrorState error={q.error} retry={() => void q.refetch()} />
      ) : !q.data?.items.length ? (
        <Empty title="Sin recepciones con este filtro">Quita el filtro para ver todas las recepciones del nodo.</Empty>
      ) : (
        <>
          <ReceptionsTable items={q.data.items} showNode={false} />
          {pager.controls(q.data.next_cursor)}
        </>
      )}
    </div>
  )
}
