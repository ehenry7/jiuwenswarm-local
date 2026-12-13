import { useTranslation } from 'react-i18next';
import type { AgentGroupCatalogItem } from '../../features/agentManagement';
import { useMarketplaceTranslation } from '../../features/marketplaceTranslation/useMarketplaceTranslation';
import { PageCard, type PageCardDefaultButton } from '../ui';

type GroupCardProps = {
  item: AgentGroupCatalogItem;
  busy: boolean;
  onOpen: (id: string) => void;
  onUse: (id: string) => void;
  onInstall: (id: string) => void;
};

export function GroupCard({ item, busy, onOpen, onUse, onInstall }: GroupCardProps) {
  const { t } = useTranslation();
  const { t: translateText } = useMarketplaceTranslation([
    item.displayName,
    item.description || '',
    ...item.tags.map((tag) => tag.label),
  ]);
  const canUse = item.installed && item.capabilities.canUse;
  const canInstall = !item.installed && item.capabilities.canInstall;
  const title = translateText(item.displayName);
  const description = translateText(item.description) || t('agentManagement.unknownDescription');
  const label = item.tags.length > 0 ? item.tags.map((tag) => translateText(tag.label)) : undefined;
  const avatar = { name: title, iconUrl: item.avatarUrl, testId: 'agent-management-group-card-avatar' };
  const defaultButton: PageCardDefaultButton | undefined = canUse
    ? {
        text: t('agentManagement.group.actions.use'),
        testId: 'agent-group-card-action',
        variant: 'use',
        disabled: busy,
        className: 'agent-management-card-action--use',
        onClick: () => onUse(item.id),
      }
    : canInstall
      ? {
          text: busy ? t('agentManagement.group.actions.installing') : t('agentManagement.group.actions.install'),
          testId: 'agent-group-card-action',
          variant: 'install',
          disabled: busy,
          busy,
          onClick: () => onInstall(item.id),
        }
      : undefined;

  return (
    <PageCard
      className="agent-management-page-card agent-group-card"
      testId={`agent-group-card-${item.id}`}
      headerTestId="agent-group-card-open"
      variant={item.id}
      onClick={() => onOpen(item.id)}
      interactive
      ariaLabel={t('agentManagement.group.card.open', { name: title })}
      avatar={avatar}
      title={title}
      label={label}
      description={description}
      defaultButton={defaultButton}
    />
  );
}
